import os
import tkinter as tk
from tkinter import ttk, filedialog, messagebox

import config
from app import i18n, telemetry
from app.i18n import t
from app.db.queries import get_setting, set_setting
from app.practice_experience import (
    ALL_FEATURES, EVERYDAY_ENGLISH, KOREAN_CPX, get_experience, set_experience,
)
from app.ui import widgets
from app.voice.mic_level import pcm16_rms
from app.voice.session_safety import QUIET_MIC_RMS_THRESHOLD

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


def theme_surface() -> str:
    """Section bodies are plain ``tk.Frame``s (no ``ttk`` style), so nested
    frames need their bg named explicitly to match the accordion body."""
    from app.ui import theme
    return theme.PALETTE["surface"]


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
                 on_appearance_changed=None, on_open_import=None,
                 on_experience_changed=None):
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
        self._on_experience_changed = on_experience_changed
        self._on_open_import = on_open_import
        self._initial_values: dict = {}
        self._build_ui()
        self._load_settings()
        self._retint_default_backgrounds()
        # A real settings window, not a phone sheet: auto-sizing from the
        # scroll canvas's tiny default request opened it at ~480x360, which
        # clipped each key row's "Test key" / "Get a free key" controls and
        # showed three settings at a time. place_window clamps to the screen.
        from app.ui import dialogs
        dialogs.place_window(self.win, parent, 720, 640, min_size=(560, 420))
        # Snapshot initial values AFTER _load_settings so we can detect changes
        self.win.after(0, self._snapshot_initial)
        self.win.protocol("WM_DELETE_WINDOW", self._on_close)

    def _snapshot_initial(self) -> None:
        """Record current widget values so we can detect unsaved changes on close."""
        self._initial_values = self._current_values()
        self._refresh_dirty_badge()

    def _refresh_dirty_badge(self) -> None:
        """Polls rather than tracing ~40 vars individually — the badge only
        needs to be roughly live, and polling survives new fields being added
        without a matching trace_add call each time."""
        if not self.win.winfo_exists():
            return
        if self._has_unsaved_changes():
            self._dirty_badge.pack(side=tk.RIGHT, padx=(0, 10), pady=10)
        else:
            self._dirty_badge.pack_forget()
        self.win.after(500, self._refresh_dirty_badge)

    def _current_values(self) -> dict:
        values = {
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
            "dark_mode": self._dark_mode_var.get(),
            "practice_experience": self._experience_var.get(),
            "learner_audio": self._learner_audio_var.get(),
            "strict_listener": self._strict_listener_var.get(),
            "native_explanations": self._native_explanations_var.get(),
            "auto_save_corrections": self._auto_save_corrections_var.get(),
            "azure_region": self._azure_region_var.get(),
            "azure_key": self._azure_key_var.get(),
            "default_speed": round(self._default_speed_var.get(), 2),
            "keys": {name: var.get() for name, var in self._key_vars.items()},
        }
        values.update({f"analysis_model_{p}": v.get() for p, v in self._analysis_model_vars.items()})
        values.update({f"voice_model_{p}": v.get() for p, v in self._voice_model_vars.items()})
        return values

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

        # UI-20 §핵심 판단: a fixed bottom bar, always reachable — no longer at
        # the bottom of a scroll. "Unsaved changes" only shows once the first
        # snapshot exists (see _snapshot_initial/_refresh_dirty_badge).
        btn_row = dialogs.action_bar(self.win)
        dialogs.button(btn_row, t("prefs.save_button", "Save"), self._save,
                       variant="primary", scale=scale).pack(
            side=tk.RIGHT, padx=12, pady=10)
        dialogs.button(btn_row, t("prefs.cancel_button", "Cancel"), self._on_close,
                       variant="ghost", scale=scale, bold=False).pack(
            side=tk.RIGHT, pady=10)
        self._dirty_badge = tk.Label(
            btn_row, text=t("prefs.unsaved_badge", "Unsaved changes"),
            font=theme.font(8, "bold"), bg=theme.PALETTE["bg"], fg=theme.PALETTE["accent"])
        # Packed/unpacked by _refresh_dirty_badge; not shown until dirty.

        # UI-20 §핵심 판단 — a single-expand accordion (`ttk.Notebook` cannot
        # express "collapsed by default", so this is a custom stack of
        # CollapsibleSections, not tabs). Sections 1-6 + 8 below are Android's
        # 7; "Voice & Audio" has no Android equivalent (mobile has no device
        # picker) but needs a home, so it rides alongside the other
        # rarely-touched settings in spirit.
        from app.ui.widgets import AccordionGroup, ScrollableFrame
        self._accordion = AccordionGroup()
        scroll = ScrollableFrame(self.win, bg=theme.PALETTE["bg"])
        scroll.pack(fill=tk.BOTH, expand=True, padx=8, pady=(8, 0))
        accordion_root = scroll.scrollable_frame

        self._build_providers_section(accordion_root)
        self._build_practice_experience_section(accordion_root)
        self._build_practice_feedback_section(accordion_root)
        self._build_privacy_section(accordion_root)
        self._build_backup_section(accordion_root)
        self._build_advanced_section(accordion_root)
        self._build_appearance_section(accordion_root)
        self._build_about_section(accordion_root)

    def _retint_default_backgrounds(self) -> None:
        from app.ui import dialogs
        dialogs.retint_default_bg(self.win)

    # ── Accordion section helper ────────────────────────────────────────────

    def _section(self, parent: tk.Widget, title: str, expanded: bool = False) -> tk.Frame:
        """Create one accordion section, register it with the single-expand
        group, and return an inner padded+grid-ready frame for its content —
        the same padx=16/pady=12/columnconfigure(1) contract the old tab
        frames used, so each section's body content is unchanged."""
        from app.ui import theme
        from app.ui.widgets import CollapsibleSection
        section = CollapsibleSection(parent, title, expanded=expanded, bg=theme.PALETTE["surface"])
        section.pack(fill=tk.X, pady=(0, 2))
        self._accordion.add(section)
        inner = tk.Frame(section.body, padx=16, pady=12, bg=theme.PALETTE["surface"])
        inner.pack(fill=tk.BOTH, expand=True)
        inner.columnconfigure(1, weight=1)
        return inner

    def _build_appearance_section(self, parent: tk.Widget) -> None:
        f = self._section(parent, t("prefs.appearance_tab", "Appearance"))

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
        self._dark_mode_var = tk.BooleanVar()
        ttk.Checkbutton(
            f, variable=self._dark_mode_var,
            text=t("prefs.dark_mode_label",
                   "Dark mode (dark surfaces for nighttime practice)"),
        ).grid(row=6, column=0, columnspan=2, sticky="w", padx=8, pady=(4, 0))
        tk.Label(f, text=t("prefs.appearance_apply_hint",
                           "Applied when you press Save. Some already-open text "
                           "resizes fully after a restart."),
                 font=("Segoe UI", 8), foreground="#6b7280", wraplength=420,
                 justify=tk.LEFT).grid(row=7, column=0, columnspan=2, sticky="w",
                                       padx=8, pady=(8, 0))

    def _build_practice_experience_section(self, parent: tk.Widget) -> None:
        """UI-15 entry ③ — always-editable, reversible (see module docstring)."""
        f = self._section(parent, t("prefs.practice_experience_title", "Practice experience"))

        tk.Label(f, text=t("prefs.practice_experience_hint",
                           "Choose which practice modes appear. This never deletes "
                           "or filters your history or saved reviews."),
                 font=("Segoe UI", 8), foreground="#6b7280", wraplength=440,
                 justify=tk.LEFT).grid(row=0, column=0, columnspan=2, sticky="w",
                                       padx=8, pady=(0, 8))

        self._experience_var = tk.StringVar(value=ALL_FEATURES)
        ttk.Radiobutton(
            f, variable=self._experience_var, value=ALL_FEATURES,
            text=t("prefs.practice_experience_all",
                   "All features — patient conversations + everyday English"),
        ).grid(row=1, column=0, columnspan=2, sticky="w", padx=8, pady=(0, 2))
        ttk.Radiobutton(
            f, variable=self._experience_var, value=EVERYDAY_ENGLISH,
            text=t("prefs.practice_experience_everyday",
                   "Everyday English only — hides patient-communication tools"),
        ).grid(row=2, column=0, columnspan=2, sticky="w", padx=8, pady=(0, 2))
        # Korean on purpose (Android `PreferencesScreen`): the track is for Korean
        # medical students. English history and reviews are kept, only hidden.
        ttk.Radiobutton(
            f, variable=self._experience_var, value=KOREAN_CPX,
            text="한국 의사국시 CPX (한국어) — 한국어 표준화 환자와 CPX 스테이션 연습",
        ).grid(row=3, column=0, columnspan=2, sticky="w", padx=8)
        tk.Label(f, text="병력청취·신체진찰·환자교육·PPI와 진단·계획을 한국어로 채점합니다. "
                         "영어 기록과 복습은 그대로 남습니다.",
                 font=("Segoe UI", 8), foreground="#6b7280", wraplength=440,
                 justify=tk.LEFT).grid(row=4, column=0, columnspan=2, sticky="w",
                                       padx=28, pady=(0, 2))

    # ── §1 Providers & API keys ──────────────────────────────────────────────

    def _build_providers_section(self, parent: tk.Widget) -> None:
        f = self._section(parent, t("prefs.providers_title", "Providers & API keys"), expanded=True)

        tk.Label(f, text=t("prefs.apikeys_env_note",
                           "Keys set in the .env file take precedence over values entered here. "
                           "Keys are never sent anywhere except each provider's own API."),
                 font=("Segoe UI", 9), foreground="#6b7280", wraplength=460,
                 justify=tk.LEFT).grid(row=0, column=0, columnspan=2, sticky="w", pady=(0, 10))

        self._key_vars: dict[str, tk.StringVar] = {}
        self._provider_status_labels: dict[str, tk.Label] = {}
        self._provider_verification: dict[str, dict] = {}
        row = 1
        for provider, key_name, label in [
            ("gemini", "GEMINI_API_KEY", t("prefs.gemini_api_key", "Gemini API Key")),
            ("claude", "ANTHROPIC_API_KEY", t("prefs.anthropic_api_key", "Anthropic (Claude) API Key")),
            ("openai", "OPENAI_API_KEY", t("prefs.openai_api_key", "OpenAI API Key")),
        ]:
            header = tk.Frame(f, bg=theme_surface())
            header.grid(row=row, column=0, columnspan=2, sticky="w", pady=(8, 0))
            tk.Label(header, text=label, font=("Segoe UI", 10, "bold")).pack(side=tk.LEFT)
            status = tk.Label(header, text=t("prefs.status_not_set", "Not set"),
                              font=("Segoe UI", 8, "bold"), foreground="#6b7280")
            status.pack(side=tk.LEFT, padx=(10, 0))
            self._provider_status_labels[provider] = status
            row += 1

            var = tk.StringVar()
            var.trace_add("write", lambda *_a, p=provider: self._on_key_field_changed(p))
            self._key_vars[key_name] = var
            entry_row = tk.Frame(f, bg=theme_surface())
            entry_row.grid(row=row, column=0, columnspan=2, sticky="ew", pady=(2, 0))
            key_entry = tk.Entry(entry_row, textvariable=var, width=34, show="•",
                                 font=("Segoe UI", 10))
            # Buttons are packed from the right first so the key field takes
            # whatever width is left instead of pushing them out of view.
            if provider == "gemini":
                tk.Button(
                    entry_row, text=t("prefs.get_free_key_btn", "Get a free key"),
                    font=("Segoe UI", 8, "underline"), bg=theme_surface(),
                    fg="#1d4ed8", relief=tk.FLAT, cursor="hand2", borderwidth=0,
                    command=lambda: __import__("webbrowser").open(
                        "https://aistudio.google.com/apikey"),
                ).pack(side=tk.RIGHT, padx=(10, 0))
            ttk.Button(entry_row, text=t("prefs.verify_key_btn", "Test key"),
                      command=lambda p=provider: self._verify_provider_key(p)).pack(
                          side=tk.RIGHT, padx=(6, 0))
            key_entry.pack(side=tk.LEFT, fill=tk.X, expand=True)
            row += 1

        tk.Label(f,
                 text=t("prefs.apikeys_note",
                        "• Gemini key: used for voice sessions and optional shadowing TTS\n"
                        "• Anthropic key: used for post-session feedback and AI Tutor debrief\n"
                        "• OpenAI key: used for voice sessions (OpenAI Realtime backend)"),
                 font=("Segoe UI", 8), foreground="#6b7280", justify=tk.LEFT).grid(
            row=row, column=0, columnspan=2, sticky="w", pady=(12, 0))

    def _on_key_field_changed(self, provider: str) -> None:
        """Typing invalidates whatever verification result was showing."""
        self._provider_verification.pop(provider, None)
        self._refresh_provider_status(provider)

    def _refresh_provider_status(self, provider: str) -> None:
        from app.api_keys import ENV_NAMES
        label = self._provider_status_labels.get(provider)
        if label is None:
            return
        env_name = ENV_NAMES.get(provider)
        value = self._key_vars.get(env_name).get().strip() if env_name else ""
        cached = self._provider_verification.get(provider)
        if cached is not None:
            status, color = cached["status"], cached["color"]
        elif not value:
            status, color = t("prefs.status_not_set", "Not set"), "#6b7280"
        else:
            status, color = t("prefs.status_unverified", "Unverified — click Test key"), "#b45309"
        label.config(text=status, foreground=color)

    def _verify_provider_key(self, provider: str) -> None:
        from app.api_keys import ENV_NAMES
        env_name = ENV_NAMES.get(provider)
        key = self._key_vars.get(env_name).get().strip() if env_name else ""
        label = self._provider_status_labels.get(provider)
        if not key or label is None:
            return
        label.config(text=t("prefs.status_verifying", "Verifying…"), foreground="#1d4ed8")

        def worker():
            from app.api.models_fetcher import VERIFIED, filter_analysis_models, filter_live_voice_models, verify_and_fetch_models
            result = verify_and_fetch_models(provider, key)
            models = {
                "analysis": filter_analysis_models(provider, result.available_models),
                "voice": filter_live_voice_models(provider, result.available_models),
            } if result.status == VERIFIED else {}
            from app.ui.ui_dispatch import call_soon
            call_soon(self.win, self._on_key_verified, provider, result, models)

        import threading
        threading.Thread(target=worker, daemon=True).start()

    def _on_key_verified(self, provider: str, result, models: dict) -> None:
        from app.api.models_fetcher import ERROR, INVALID_KEY, VERIFIED
        label = self._provider_status_labels.get(provider)
        color = {
            VERIFIED: "#16a34a", INVALID_KEY: "#dc2626", ERROR: "#dc2626",
        }.get(result.status, "#6b7280")
        text = {
            VERIFIED: t("prefs.status_verified", "✓ Verified"),
            INVALID_KEY: t("prefs.status_invalid", "Invalid key format or rejected"),
            ERROR: t("prefs.status_error", "Could not verify (network/server error)"),
        }.get(result.status, result.status)
        self._provider_verification[provider] = {"status": text, "color": color}
        if label is not None:
            label.config(text=text, foreground=color)
        if models.get("analysis") or models.get("voice"):
            self._fetched_models[provider] = models
            self._refresh_model_comboboxes()

    # ── §3 Practice & feedback ───────────────────────────────────────────────

    def _build_practice_feedback_section(self, parent: tk.Widget) -> None:
        f = self._section(parent, t("prefs.practice_feedback_title", "Practice & feedback"))
        row = 0

        tk.Label(f, text=t("prefs.native_language_title", "Native language"),
                 font=("Segoe UI", 10, "bold")).grid(
            row=row, column=0, columnspan=2, sticky="w", pady=(0, 4)); row += 1
        self._lang_codes = list(config.NATIVE_LANGUAGES.keys())
        self._lang_var = tk.StringVar()
        self._lang_cb = ttk.Combobox(
            f, textvariable=self._lang_var, state="readonly",
            values=[config.NATIVE_LANGUAGES[c] for c in self._lang_codes], width=28,
        )
        self._lang_cb.grid(row=row, column=0, columnspan=2, sticky="w", padx=8, pady=3); row += 1
        tk.Label(f, text=t("prefs.native_language_hint",
                           "Used for L1-aware feedback and language-specific drills. "
                           "It does not change the app UI language."),
                 font=("Segoe UI", 8), foreground="#6b7280", wraplength=440,
                 justify=tk.LEFT).grid(row=row, column=0, columnspan=2, sticky="w", padx=8); row += 1

        tk.Label(f, text=t("prefs.ui_language", "Display language:"),
                 font=("Segoe UI", 10)).grid(row=row, column=0, sticky="w", padx=8, pady=(10, 3))
        self._ui_lang_codes = list(config.UI_LANGUAGES.keys())
        self._ui_lang_var = tk.StringVar()
        self._ui_lang_cb = ttk.Combobox(
            f, textvariable=self._ui_lang_var, state="readonly",
            values=[config.UI_LANGUAGES[c] for c in self._ui_lang_codes], width=22,
        )
        self._ui_lang_cb.grid(row=row, column=1, sticky="w", pady=(10, 3)); row += 1
        tk.Label(f, text=t("prefs.ui_language_hint",
                           "Restart to fully apply. Untranslated text stays in English."),
                 font=("Segoe UI", 8), foreground="#6b7280", wraplength=440,
                 justify=tk.LEFT).grid(row=row, column=0, columnspan=2, sticky="w", padx=8); row += 1

        ttk.Separator(f, orient=tk.HORIZONTAL).grid(
            row=row, column=0, columnspan=2, sticky="ew", pady=12); row += 1

        tk.Label(f, text=t("prefs.ai_pace_title", "AI Speaking Pace"), font=("Segoe UI", 10, "bold")).grid(
            row=row, column=0, columnspan=2, sticky="w", pady=(0, 4)); row += 1
        self._pace_var = tk.StringVar(value=t("prefs.pace_normal", "Normal US clinic"))
        ttk.Combobox(f, textvariable=self._pace_var, state="readonly",
                    values=list(PACE_LABEL_TO_CODE.keys()), width=28).grid(
            row=row, column=0, columnspan=2, sticky="w", padx=8); row += 1

        tk.Label(f, text=t("prefs.default_speed_title", "Default patient speed"),
                 font=("Segoe UI", 10, "bold")).grid(
            row=row, column=0, columnspan=2, sticky="w", pady=(10, 4)); row += 1
        self._default_speed_var = tk.DoubleVar(value=1.0)
        ttk.Scale(f, from_=0.5, to=2.5, orient=tk.HORIZONTAL,
                 variable=self._default_speed_var, length=220).grid(
            row=row, column=0, columnspan=2, sticky="w", padx=8); row += 1
        tk.Label(f, text=t("prefs.default_speed_hint",
                           "Applied automatically at the start of every session — the in-session "
                           "speed dial can still override it live. Immediately effective."),
                 font=("Segoe UI", 8), foreground="#6b7280", wraplength=440,
                 justify=tk.LEFT).grid(row=row, column=0, columnspan=2, sticky="w", padx=8); row += 1

        ttk.Separator(f, orient=tk.HORIZONTAL).grid(
            row=row, column=0, columnspan=2, sticky="ew", pady=12); row += 1

        # UI-20 §핵심 판단 (staged vs immediate): every toggle below writes the
        # setting the moment it's clicked, matching Android — these are NOT
        # part of the staged Save flow, unlike everything above this line.
        tk.Label(f, text=t("prefs.aids_title", "Practice aids"), font=("Segoe UI", 10, "bold")).grid(
            row=row, column=0, columnspan=2, sticky="w", pady=(0, 4)); row += 1

        self._guided_default_var = tk.BooleanVar(
            value=get_setting("guided_mode_enabled", "false") == "true")
        ttk.Checkbutton(
            f, variable=self._guided_default_var,
            text=t("prefs.guided_default", "Guided mode on by default (step-by-step scaffolding)"),
            command=lambda: self._set_immediate("guided_mode_enabled", self._guided_default_var),
        ).grid(row=row, column=0, columnspan=2, sticky="w", padx=8); row += 1

        self._open_book_default_var = tk.BooleanVar(
            value=get_setting("open_book_enabled", "false") == "true")
        ttk.Checkbutton(
            f, variable=self._open_book_default_var,
            text=t("prefs.open_book_default", "Open Book on by default (case answer sheet)"),
            command=self._on_open_book_default_toggle,
        ).grid(row=row, column=0, columnspan=2, sticky="w", padx=8); row += 1

        self._mic_policy_frame = tk.Frame(f, bg=theme_surface())
        self._mic_policy_frame.grid(row=row, column=0, columnspan=2, sticky="w", padx=26); row += 1
        from app.analysis.open_book import OpenBookMicPolicy
        self._mic_policy_var = tk.StringVar(
            value=get_setting("open_book_mic_policy", OpenBookMicPolicy.READING.value))
        for value, label_key, label_default in [
            (OpenBookMicPolicy.READING.value, "prefs.mic_policy_reading",
             "Mute only while reading (diagnosis/candidates) — unmutes to say things aloud"),
            (OpenBookMicPolicy.ALWAYS.value, "prefs.mic_policy_always",
             "Mute for as long as the sheet is open"),
            (OpenBookMicPolicy.NEVER.value, "prefs.mic_policy_never",
             "Never mute for Open Book"),
        ]:
            ttk.Radiobutton(
                self._mic_policy_frame, variable=self._mic_policy_var, value=value,
                text=t(label_key, label_default),
                command=lambda: self._set_immediate("open_book_mic_policy", self._mic_policy_var),
            ).pack(anchor="w")
        self._refresh_mic_policy_visibility()

        self._phrasebook_default_var = tk.BooleanVar(
            value=get_setting("phrasebook_enabled", "false") == "true")
        ttk.Checkbutton(
            f, variable=self._phrasebook_default_var,
            text=t("prefs.phrasebook_default", "Everyday phrasebook on by default"),
            command=lambda: self._set_immediate("phrasebook_enabled", self._phrasebook_default_var),
        ).grid(row=row, column=0, columnspan=2, sticky="w", padx=8); row += 1

        ttk.Separator(f, orient=tk.HORIZONTAL).grid(
            row=row, column=0, columnspan=2, sticky="ew", pady=12); row += 1

        self._strict_listener_var = tk.BooleanVar()
        ttk.Checkbutton(
            f, variable=self._strict_listener_var,
            text=t("prefs.strict_listener", "Strict listener mode (exam-style speaking judgment)"),
        ).grid(row=row, column=0, columnspan=2, sticky="w", padx=8); row += 1

        self._native_explanations_var = tk.BooleanVar()
        ttk.Checkbutton(
            f, variable=self._native_explanations_var,
            text=t("prefs.native_explanations", "Explain corrections in my native language"),
        ).grid(row=row, column=0, columnspan=2, sticky="w", padx=8); row += 1

        self._auto_save_corrections_var = tk.BooleanVar()
        ttk.Checkbutton(
            f, variable=self._auto_save_corrections_var,
            text=t("prefs.auto_save_corrections", "Auto-save high-confidence corrections to review"),
        ).grid(row=row, column=0, columnspan=2, sticky="w", padx=8); row += 1

    def _on_open_book_default_toggle(self) -> None:
        self._set_immediate("open_book_enabled", self._open_book_default_var)
        self._refresh_mic_policy_visibility()

    def _refresh_mic_policy_visibility(self) -> None:
        # §Open Book 마이크 정책: only meaningful once Open Book is on.
        if self._open_book_default_var.get():
            self._mic_policy_frame.grid()
        else:
            self._mic_policy_frame.grid_remove()

    @staticmethod
    def _set_immediate(key: str, var) -> None:
        value = var.get()
        if isinstance(value, bool):
            set_setting(key, "true" if value else "false")
        else:
            set_setting(key, str(value))

    # ── §4 Data & privacy ────────────────────────────────────────────────────

    def _build_privacy_section(self, parent: tk.Widget) -> None:
        f = self._section(parent, t("prefs.privacy_title", "Data & privacy"))

        self._learner_audio_var = tk.BooleanVar()
        ttk.Checkbutton(
            f, variable=self._learner_audio_var,
            text=t("prefs.learner_audio_saving", "Save my spoken turns as clips (for review/playback)"),
        ).grid(row=0, column=0, columnspan=2, sticky="w", padx=8)

        self._pron_var = tk.BooleanVar()
        ttk.Checkbutton(
            f, variable=self._pron_var,
            text=t("prefs.pronunciation_label", "Analyze mic audio for L1 pronunciation errors after each session"),
        ).grid(row=1, column=0, columnspan=2, sticky="w", padx=8, pady=(8, 0))
        tk.Label(
            f,
            text=t("prefs.pronunciation_warning", "⚠ Requires headphones (no echo).  Sends mic audio to Gemini — adds ~$0.01/session."),
            font=("Segoe UI", 8), foreground="#b45309", wraplength=440, justify=tk.LEFT,
        ).grid(row=2, column=0, columnspan=2, sticky="w", padx=8, pady=(0, 4))

        ttk.Separator(f, orient=tk.HORIZONTAL).grid(row=3, column=0, columnspan=2, sticky="ew", pady=12)

        self._reminder_var = tk.BooleanVar(
            value=get_setting("practice_reminder_enabled", "false") == "true")
        ttk.Checkbutton(
            f, variable=self._reminder_var,
            text=t("prefs.practice_reminder", "Remind me to practice"),
            command=lambda: self._set_immediate("practice_reminder_enabled", self._reminder_var),
        ).grid(row=4, column=0, columnspan=2, sticky="w", padx=8)
        tk.Label(
            f,
            text=t("prefs.practice_reminder_hint",
                   "Immediately effective — schedules/cancels a local notification."),
            font=("Segoe UI", 8), foreground="#6b7280", wraplength=440, justify=tk.LEFT,
        ).grid(row=5, column=0, columnspan=2, sticky="w", padx=8, pady=(0, 8))

        ttk.Separator(f, orient=tk.HORIZONTAL).grid(row=6, column=0, columnspan=2, sticky="ew", pady=12)

        tk.Label(f, text=t("prefs.telemetry_title", "Anonymous usage statistics"),
                 font=("Segoe UI", 10, "bold")).grid(
            row=7, column=0, columnspan=2, sticky="w", pady=(0, 4))
        self._telemetry_var = tk.BooleanVar()
        ttk.Checkbutton(
            f, variable=self._telemetry_var,
            text=t("prefs.telemetry_toggle",
                   "Share anonymous usage stats to support this free project"),
        ).grid(row=8, column=0, columnspan=2, sticky="w", padx=8)
        tk.Label(
            f,
            text=t("prefs.telemetry_detail",
                   "Collected: session start/end, mode, session length, app version, OS, "
                   "UI/native language, country (from system locale), rounded average score.\n"
                   "Never collected: audio, transcripts, API keys, names, or any free text.\n"
                   "Sent with a random anonymous ID and can be turned off anytime."),
            font=("Segoe UI", 8), foreground="#6b7280", wraplength=460, justify=tk.LEFT,
        ).grid(row=9, column=0, columnspan=2, sticky="w", padx=8, pady=(4, 0))

    # ── §5 Backup & restore ──────────────────────────────────────────────────

    def _build_backup_section(self, parent: tk.Widget) -> None:
        f = self._section(parent, t("prefs.backup_title", "Backup & restore"))

        import_card = tk.Frame(f, bg="#eff6ff", highlightthickness=1,
                               highlightbackground="#bfdbfe")
        import_card.grid(row=0, column=0, columnspan=2, sticky="ew", pady=(0, 12))
        tk.Label(import_card, text=t("prefs.import_transcript_title", "📄 Import a conversation"),
                 font=("Segoe UI", 10, "bold"), bg="#eff6ff", fg="#1d4ed8").pack(
            anchor="w", padx=10, pady=(8, 2))
        tk.Label(import_card,
                 text=t("prefs.import_transcript_hint",
                        "The permanent home for this once the dashboard card is dismissed — "
                        "paste a transcript from another app for feedback."),
                 font=("Segoe UI", 8), bg="#eff6ff", fg="#1e40af", wraplength=420,
                 justify=tk.LEFT).pack(anchor="w", padx=10)
        ttk.Button(import_card, text=t("prefs.import_transcript_btn", "Open Import"),
                  command=self._open_import_transcript).pack(anchor="w", padx=10, pady=(6, 10))

        ttk.Separator(f, orient=tk.HORIZONTAL).grid(row=1, column=0, columnspan=2, sticky="ew", pady=(0, 12))

        tk.Label(f, text=t("prefs.docx_folder", "Docx export folder:"), font=("Segoe UI", 10)).grid(
            row=2, column=0, sticky="w", padx=8, pady=3)
        self._docx_dir_var = tk.StringVar()
        docx_row = tk.Frame(f)
        docx_row.grid(row=2, column=1, sticky="ew")
        tk.Entry(docx_row, textvariable=self._docx_dir_var, width=24, font=("Segoe UI", 10)).pack(side=tk.LEFT)
        ttk.Button(docx_row, text=t("prefs.browse_button", "Browse…"), command=self._browse_docx_dir).pack(side=tk.LEFT, padx=4)

        self._auto_save_var = tk.BooleanVar()
        ttk.Checkbutton(f, variable=self._auto_save_var,
                        text=t("prefs.auto_save_label", "Save a report automatically after every session")).grid(
            row=3, column=0, columnspan=2, sticky="w", padx=8, pady=3)

        self._student_soap_var = tk.BooleanVar()
        ttk.Checkbutton(f, variable=self._student_soap_var,
                        text=t("prefs.student_soap_label", "Require typing SOAP note after session")).grid(
            row=4, column=0, columnspan=2, sticky="w", padx=8, pady=3)

        ttk.Separator(f, orient=tk.HORIZONTAL).grid(row=5, column=0, columnspan=2, sticky="ew", pady=12)

        tk.Label(f, text=t("prefs.encrypted_backup_title", "Encrypted full backup"),
                 font=("Segoe UI", 10, "bold")).grid(row=6, column=0, columnspan=2, sticky="w", pady=(0, 4))
        tk.Label(f, text=t("prefs.encrypted_backup_hint",
                           "Not available yet in this build — coming in a future update. "
                           "Your practice folder (below) is still copied automatically as a "
                           "local safety net."),
                 font=("Segoe UI", 8), foreground="#6b7280", wraplength=440,
                 justify=tk.LEFT).grid(row=7, column=0, columnspan=2, sticky="w", padx=8)
        backup_btn_row = tk.Frame(f)
        backup_btn_row.grid(row=8, column=0, columnspan=2, sticky="w", padx=8, pady=(6, 8))
        ttk.Button(backup_btn_row, text=t("prefs.export_backup_btn", "Export backup"),
                  state="disabled").pack(side=tk.LEFT, padx=(0, 6))
        ttk.Button(backup_btn_row, text=t("prefs.restore_backup_btn", "Restore backup"),
                  state="disabled").pack(side=tk.LEFT)
        tk.Label(f, text=t("prefs.backup_folder", "Backup folder:"), font=("Segoe UI", 10)).grid(
            row=9, column=0, sticky="w", padx=8, pady=3)
        self._backup_dir_var = tk.StringVar()
        backup_row = tk.Frame(f)
        backup_row.grid(row=9, column=1, sticky="ew")
        tk.Entry(backup_row, textvariable=self._backup_dir_var, width=24, font=("Segoe UI", 10)).pack(side=tk.LEFT)
        ttk.Button(backup_row, text=t("prefs.browse_button", "Browse…"), command=self._browse_backup_dir).pack(side=tk.LEFT, padx=4)

    def _open_import_transcript(self) -> None:
        opener = getattr(self, "_on_open_import", None)
        if opener is None:
            return
        self._stop_mic_test()
        self._stop_beep()
        if self._has_unsaved_changes():
            answer = self._prompt_unsaved()
            if answer is None:
                return
            if answer is True:
                self._save()  # saves settings and destroys the window
                opener()
                return
        self.win.destroy()
        opener()

    # ── §6 Advanced ───────────────────────────────────────────────────────────

    def _build_advanced_section(self, parent: tk.Widget) -> None:
        f = self._section(parent, t("prefs.advanced_title", "Advanced"))
        row = 0
        tk.Label(f, text=t("prefs.advanced_hint",
                           "The defaults are already correct for most learners — nothing here "
                           "needs to change."),
                 font=("Segoe UI", 8), foreground="#6b7280", wraplength=460,
                 justify=tk.LEFT).grid(row=row, column=0, columnspan=2, sticky="w", pady=(0, 10)); row += 1

        tk.Label(f, text=t("prefs.voice_backend_title", "Voice Backend"), font=("Segoe UI", 10, "bold")).grid(
            row=row, column=0, columnspan=2, sticky="w", pady=(0, 4)); row += 1
        self._backend_var = tk.StringVar(value="gemini")
        backend_row = tk.Frame(f)
        backend_row.grid(row=row, column=0, columnspan=2, sticky="w", padx=8); row += 1
        for label_key, label_default, value in [
            ("prefs.demo_no_api", "Demo (No API)", "demo"),
            ("prefs.gemini_live", "Gemini Live", "gemini"),
            ("prefs.openai_realtime", "OpenAI Realtime", "openai"),
        ]:
            ttk.Radiobutton(backend_row, text=t(label_key, label_default),
                            variable=self._backend_var, value=value).pack(side=tk.LEFT, padx=(0, 12))

        tk.Label(f, text=t("prefs.feedback_ai_title", "Feedback AI (post-session analysis)"),
                 font=("Segoe UI", 10, "bold")).grid(
            row=row, column=0, columnspan=2, sticky="w", pady=(10, 4)); row += 1
        self._feedback_var = tk.StringVar(value="claude")
        fb_row = tk.Frame(f)
        fb_row.grid(row=row, column=0, columnspan=2, sticky="w", padx=8); row += 1
        for label_key, label_default, value in [
            ("prefs.demo_no_api_feedback", "Demo (No API)", "demo"),
            ("prefs.feedback_claude", "Claude", "claude"),
            ("prefs.feedback_gemini", "Gemini", "gemini"),
            ("prefs.feedback_openai", "OpenAI", "openai"),
        ]:
            ttk.Radiobutton(fb_row, text=t(label_key, label_default),
                            variable=self._feedback_var, value=value).pack(side=tk.LEFT, padx=(0, 12))

        # §스펙: 제공자별로 항상 보이는 콤보박스 3+2개 — 현재 선택된 백엔드에
        # 따라 하나만 보이는 방식이 아니다 (다른 두 백엔드용 키도 함께 저장해
        # 둔 채 전환할 수 있어야 하므로).
        tk.Label(f, text=t("prefs.analysis_model_title", "Analysis model (per provider)"),
                 font=("Segoe UI", 10, "bold")).grid(
            row=row, column=0, columnspan=2, sticky="w", pady=(10, 4)); row += 1
        self._analysis_model_vars: dict[str, tk.StringVar] = {}
        self._analysis_model_cbs: dict[str, ttk.Combobox] = {}
        for provider, label_key, label_default in [
            ("gemini", "prefs.analysis_model_gemini", "Gemini:"),
            ("openai", "prefs.analysis_model_openai", "OpenAI:"),
            ("claude", "prefs.analysis_model_claude", "Claude:"),
        ]:
            tk.Label(f, text=t(label_key, label_default), font=("Segoe UI", 10)).grid(
                row=row, column=0, sticky="w", padx=8, pady=2)
            var = tk.StringVar()
            self._analysis_model_vars[provider] = var
            cb = ttk.Combobox(f, textvariable=var, state="readonly", width=28)
            cb.grid(row=row, column=1, sticky="w", pady=2)
            self._analysis_model_cbs[provider] = cb
            row += 1

        tk.Label(f, text=t("prefs.voice_model_title", "Voice model (per provider)"),
                 font=("Segoe UI", 10, "bold")).grid(
            row=row, column=0, columnspan=2, sticky="w", pady=(10, 4)); row += 1
        self._voice_model_vars: dict[str, tk.StringVar] = {}
        self._voice_model_cbs: dict[str, ttk.Combobox] = {}
        for provider, label_key, label_default in [
            ("gemini", "prefs.voice_model_gemini", "Gemini Live:"),
            ("openai", "prefs.voice_model_openai", "OpenAI Realtime:"),
        ]:
            tk.Label(f, text=t(label_key, label_default), font=("Segoe UI", 10)).grid(
                row=row, column=0, sticky="w", padx=8, pady=2)
            var = tk.StringVar()
            self._voice_model_vars[provider] = var
            cb = ttk.Combobox(f, textvariable=var, state="readonly", width=28)
            cb.grid(row=row, column=1, sticky="w", pady=2)
            self._voice_model_cbs[provider] = cb
            row += 1
        tk.Label(f, text=t("prefs.model_hint",
                           "Populated from \"Test key\" above once a key verifies; falls back to a "
                           "built-in list otherwise. Not yet read by analysis/voice calls in this "
                           "build — saved for a future release."),
                 font=("Segoe UI", 8), foreground="#6b7280", wraplength=440,
                 justify=tk.LEFT).grid(row=row, column=0, columnspan=2, sticky="w", padx=8); row += 1
        self._fetched_models: dict[str, dict] = {}
        self._refresh_model_comboboxes()

        ttk.Separator(f, orient=tk.HORIZONTAL).grid(
            row=row, column=0, columnspan=2, sticky="ew", pady=12); row += 1

        tk.Label(f, text=t("prefs.azure_title", "Azure Speech (optional pronunciation evidence)"),
                 font=("Segoe UI", 10, "bold")).grid(
            row=row, column=0, columnspan=2, sticky="w", pady=(0, 4)); row += 1
        tk.Label(f, text=t("prefs.azure_region_label", "Region:"), font=("Segoe UI", 10)).grid(
            row=row, column=0, sticky="w", padx=8, pady=3)
        self._azure_region_var = tk.StringVar()
        tk.Entry(f, textvariable=self._azure_region_var, width=20,
                font=("Segoe UI", 10)).grid(row=row, column=1, sticky="w", pady=3); row += 1
        tk.Label(f, text=t("prefs.azure_key_label", "Key:"), font=("Segoe UI", 10)).grid(
            row=row, column=0, sticky="w", padx=8, pady=3)
        self._azure_key_var = tk.StringVar()
        tk.Entry(f, textvariable=self._azure_key_var, width=38, show="•",
                font=("Segoe UI", 10)).grid(row=row, column=1, sticky="w", pady=3); row += 1

        ttk.Separator(f, orient=tk.HORIZONTAL).grid(
            row=row, column=0, columnspan=2, sticky="ew", pady=12); row += 1

        tk.Label(f, text=t("prefs.tts_title", "TTS Engine (Shadowing)"), font=("Segoe UI", 10, "bold")).grid(
            row=row, column=0, columnspan=2, sticky="w", pady=(0, 4)); row += 1
        self._tts_var = tk.StringVar(value="windows")
        tts_row = tk.Frame(f)
        tts_row.grid(row=row, column=0, columnspan=2, sticky="w", padx=8); row += 1
        for label_key, label_default, value in [
            ("prefs.tts_windows", "Windows Default (Free)", "windows"),
            ("prefs.tts_gemini", "Gemini ($)", "gemini"),
            ("prefs.tts_openai", "OpenAI ($)", "openai"),
        ]:
            ttk.Radiobutton(tts_row, text=t(label_key, label_default),
                            variable=self._tts_var, value=value).pack(side=tk.LEFT, padx=(0, 12))

        tk.Label(f, text=t("prefs.echo_prevention_title", "Echo Prevention"), font=("Segoe UI", 10, "bold")).grid(
            row=row, column=0, columnspan=2, sticky="w", pady=(10, 4)); row += 1
        self._mute_speaking_var = tk.BooleanVar()
        ttk.Checkbutton(
            f, variable=self._mute_speaking_var,
            text=t("prefs.mute_while_speaking", "Mute microphone while AI is speaking"),
        ).grid(row=row, column=0, columnspan=2, sticky="w", padx=8); row += 1

        ttk.Separator(f, orient=tk.HORIZONTAL).grid(
            row=row, column=0, columnspan=2, sticky="ew", pady=12); row += 1

        tk.Label(f, text=t("prefs.microphone_title", "Microphone"), font=("Segoe UI", 10, "bold")).grid(
            row=row, column=0, columnspan=2, sticky="w", pady=(0, 4)); row += 1
        mic_row = tk.Frame(f)
        mic_row.grid(row=row, column=0, columnspan=2, sticky="ew", padx=8); row += 1
        system_default_label = t("prefs.system_default", "(system default)")
        self._mic_var = tk.StringVar(value=system_default_label)
        devices = [system_default_label]
        try:
            from app.voice.audio_io import list_input_devices
            devices += list_input_devices()
        except Exception:
            pass
        self._mic_cb = ttk.Combobox(mic_row, textvariable=self._mic_var,
                                    values=devices, width=42, state="readonly")
        self._mic_cb.pack(side=tk.LEFT)
        self._mic_cb.bind("<<ComboboxSelected>>", lambda e: self._stop_mic_test())
        self._mic_test_btn = ttk.Button(mic_row, text=t("prefs.test_mic", "Test Mic"), command=self._toggle_mic_test)
        self._mic_test_btn.pack(side=tk.LEFT, padx=6)

        self._mic_level_var = tk.StringVar(value="")
        self._mic_level_label = tk.Label(f, textvariable=self._mic_level_var,
                                         font=("Segoe UI", 10), foreground="#16a34a", anchor="w")
        self._mic_level_label.grid(row=row, column=0, columnspan=2, sticky="ew", padx=8); row += 1

        tk.Label(f, text=t("prefs.speaker_title", "Speaker / Headphones"), font=("Segoe UI", 10, "bold")).grid(
            row=row, column=0, columnspan=2, sticky="w", pady=(10, 4)); row += 1
        spk_row = tk.Frame(f)
        spk_row.grid(row=row, column=0, columnspan=2, sticky="ew", padx=8); row += 1
        self._spk_var = tk.StringVar(value=system_default_label)
        out_devices = [system_default_label]
        try:
            from app.voice.audio_io import list_output_devices
            out_devices += list_output_devices()
        except Exception:
            pass
        self._spk_cb = ttk.Combobox(spk_row, textvariable=self._spk_var,
                                    values=out_devices, width=42, state="readonly")
        self._spk_cb.pack(side=tk.LEFT)
        ttk.Button(spk_row, text=t("prefs.test_speaker", "Test Speaker"), command=self._test_speaker).pack(side=tk.LEFT, padx=6)

    def _refresh_model_comboboxes(self) -> None:
        """Refills every per-provider combobox from a verified key's fetched
        list when available, else the built-in preset fallback — called once
        at build time and again after each successful "Test key" verify."""
        from app.api.models_fetcher import (
            CLAUDE_ANALYSIS_PRESETS, GEMINI_ANALYSIS_PRESETS, GEMINI_LIVE_PRESETS,
            OPENAI_ANALYSIS_PRESETS, OPENAI_LIVE_PRESETS,
        )
        analysis_fallback = {
            "gemini": GEMINI_ANALYSIS_PRESETS, "openai": OPENAI_ANALYSIS_PRESETS,
            "claude": CLAUDE_ANALYSIS_PRESETS,
        }
        for provider, cb in self._analysis_model_cbs.items():
            fetched = self._fetched_models.get(provider, {}).get("analysis")
            cb["values"] = fetched or analysis_fallback.get(provider, [])

        voice_fallback = {"gemini": GEMINI_LIVE_PRESETS, "openai": OPENAI_LIVE_PRESETS}
        for provider, cb in self._voice_model_cbs.items():
            fetched = self._fetched_models.get(provider, {}).get("voice")
            cb["values"] = fetched or voice_fallback.get(provider, [])

    # ── §7 About ─────────────────────────────────────────────────────────────

    def _build_about_section(self, parent: tk.Widget) -> None:
        f = self._section(parent, t("prefs.about_title", "About"))
        version = getattr(config, "APP_VERSION", "")
        tk.Label(f, text=t("prefs.about_version", "Version {version}", version=version or "—"),
                 font=("Segoe UI", 10)).grid(row=0, column=0, columnspan=2, sticky="w", pady=(0, 8))
        ttk.Button(f, text=t("prefs.check_updates_btn", "Check for updates"),
                  command=self._check_for_updates).grid(row=1, column=0, sticky="w", padx=8)
        self._update_status_var = tk.StringVar(value="")
        tk.Label(f, textvariable=self._update_status_var, font=("Segoe UI", 8),
                foreground="#6b7280", wraplength=440, justify=tk.LEFT).grid(
            row=2, column=0, columnspan=2, sticky="w", padx=8, pady=(4, 10))

        for label_key, label_default, url in [
            ("prefs.about_website", "Website", "https://bedsideenglish.com/"),
            ("prefs.about_github", "GitHub", "https://github.com"),
            ("prefs.about_privacy", "Privacy policy", "https://bedsideenglish.com/privacy"),
        ]:
            link = tk.Label(f, text=t(label_key, label_default), font=("Segoe UI", 9, "underline"),
                            fg="#1d4ed8", cursor="hand2")
            link.grid(sticky="w", padx=8, pady=1)
            link.bind("<Button-1>", lambda e, u=url: __import__("webbrowser").open(u))

    def _check_for_updates(self) -> None:
        """Mirrors ``main_window._check_for_updates``: ``updates.check_async``
        only calls back when a newer release exists, so a manual check needs
        its own fetch to also report "you're already up to date" — otherwise
        the button reads as broken when there's nothing new."""
        from app import updates
        if not updates.is_configured():
            self._update_status_var.set(
                t("prefs.updates_not_configured", "Update checking is not configured for this build."))
            return
        self._update_status_var.set(t("prefs.checking_updates", "Checking…"))

        import threading

        def _run() -> None:
            latest = updates._fetch_latest()
            if latest and updates.is_newer(latest["version"], config.APP_VERSION):
                self.win.after(0, lambda: self._update_status_var.set(
                    t("prefs.update_available", "A new version ({version}) is available.",
                      version=latest["version"])))
            else:
                self.win.after(0, lambda: self._update_status_var.set(
                    t("prefs.up_to_date", "You're on the latest version.")))

        threading.Thread(target=_run, name="prefs-update-check", daemon=True).start()

    # ── Mic test ─────────────────────────────────────────────────────────────

    # Shared with the in-session meter (ledger LOG-36): both answer the same
    # question for the same learner, so they step at the same places.
    _BARS = widgets.MIC_BARS
    _BAR_THRESHOLDS = widgets.MIC_BAR_THRESHOLDS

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
        level = pcm16_rms(data)
        if level:
            self._test_level = level

    def _poll_test_level(self) -> None:
        if self._test_capture is None:
            return
        # Keep the stream alive: Realtek/Intel SST WASAPI drivers silently kill
        # streams; ensure_alive() detects the stale timestamp and reopens.
        self._test_capture.ensure_alive()
        lvl = self._test_level
        bars = widgets.mic_level_bar(lvl)
        if lvl < 50:
            verdict = t("prefs.mic_no_signal", "No signal — check mic permissions or try a different device")
            color = "#dc2626"
        elif lvl < QUIET_MIC_RMS_THRESHOLD:
            verdict = t("prefs.mic_quiet", "Quiet — speak louder or move closer to the mic")
            color = "#d97706"
        elif lvl < 800:
            verdict = t("prefs.mic_good", "Good — mic is working")
            color = "#16a34a"
        else:
            verdict = t("prefs.mic_strong", "Strong signal — good to go")
            color = "#16a34a"
        self._mic_level_var.set(t("prefs.mic_level", "Input level: {bars}  {verdict}", bars=bars, verdict=verdict))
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

    def _prompt_unsaved(self):
        """True = save, False = discard, None = cancel — matches
        ``messagebox.askyesnocancel``. Shared by the Cancel/× path and the
        Backup-section "Open Import" shortcut, which both need to gate on
        unsaved changes before leaving the window."""
        return messagebox.askyesnocancel(
            t("prefs.unsaved_title", "Unsaved Changes"),
            t("prefs.unsaved_prompt", "You have unsaved changes.\n\nSave before closing?"),
            parent=self.win,
        )

    def _on_close(self) -> None:
        self._stop_mic_test()
        self._stop_beep()
        if self._has_unsaved_changes():
            answer = self._prompt_unsaved()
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
        self._dark_mode_var.set(get_setting("dark_mode", "false") == "true")
        self._experience_var.set(get_experience() or ALL_FEATURES)
        # Load API keys from env (masked)
        import os as _os
        for key_name in self._key_vars:
            env_val = _os.environ.get(key_name, "")
            self._key_vars[key_name].set(env_val)
        from app.api_keys import ENV_NAMES
        for provider in ENV_NAMES:
            self._refresh_provider_status(provider)

        # §5 new save-gated settings
        self._learner_audio_var.set(get_setting("learner_audio_saving_enabled", "true") == "true")
        self._strict_listener_var.set(get_setting("strict_listener_enabled", "false") == "true")
        self._native_explanations_var.set(get_setting("native_explanations_enabled", "false") == "true")
        self._auto_save_corrections_var.set(get_setting("correction_auto_save_enabled", "true") == "true")
        self._azure_region_var.set(get_setting("azure_speech_region", ""))
        self._azure_key_var.set(get_setting("azure_speech_key", ""))
        try:
            self._default_speed_var.set(float(get_setting("playback_speed", "1.0")))
        except (TypeError, ValueError):
            self._default_speed_var.set(1.0)
        for provider, var in self._analysis_model_vars.items():
            var.set(get_setting(f"analysis_model_{provider}", ""))
        for provider, var in self._voice_model_vars.items():
            var.set(get_setting(f"voice_model_{provider}", ""))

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
        prev_experience = get_experience()
        set_experience(self._experience_var.get())
        experience_changed = (prev_experience or ALL_FEATURES) != self._experience_var.get()

        # §5 new save-gated settings (Appendix C)
        set_setting("learner_audio_saving_enabled", "true" if self._learner_audio_var.get() else "false")
        set_setting("strict_listener_enabled", "true" if self._strict_listener_var.get() else "false")
        set_setting("native_explanations_enabled", "true" if self._native_explanations_var.get() else "false")
        set_setting("correction_auto_save_enabled", "true" if self._auto_save_corrections_var.get() else "false")
        set_setting("azure_speech_region", self._azure_region_var.get().strip())
        set_setting("azure_speech_key", self._azure_key_var.get().strip())
        set_setting("playback_speed", f"{self._default_speed_var.get():.2f}")
        for provider, var in self._analysis_model_vars.items():
            set_setting(f"analysis_model_{provider}", var.get())
        for provider, var in self._voice_model_vars.items():
            set_setting(f"voice_model_{provider}", var.get())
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
        prev_dark = get_setting("dark_mode", "false")
        new_scale = "1.00"
        for key, default, scale in _TEXT_SIZE_LABELS:
            if t(key, default) == self._text_size_var.get():
                new_scale = f"{scale:.2f}"
                break
        set_setting("font_scale", new_scale)
        new_contrast = "true" if self._high_contrast_var.get() else "false"
        set_setting("high_contrast", new_contrast)
        new_dark = "true" if self._dark_mode_var.get() else "false"
        set_setting("dark_mode", new_dark)
        appearance_changed = (new_scale != prev_scale or new_contrast != prev_contrast
                               or new_dark != prev_dark)
        if appearance_changed and self._on_appearance_changed:
            self._on_appearance_changed()

        lang_changed = (new_lang_code != prev_lang)
        if lang_changed and self._on_language_changed:
            self._on_language_changed()
        # The main window swaps its tabs for the chosen track (the Korean CPX
        # track replaces Home and History; Everyday swaps the home tab).
        if experience_changed and self._on_experience_changed:
            self._on_experience_changed()

        msg = t("prefs.saved", "Settings saved.")
        if lang_changed:
            msg += t("prefs.lang_refreshed", "\n\nNative language changed — the case list has been refreshed.")
        if ui_changed:
            msg += t("prefs.ui_lang_restart", "\n\nDisplay language changed — restart the app to fully apply it.")
        messagebox.showinfo(t("prefs.title", "Preferences"), msg)
        self._initial_values = self._current_values()  # reset dirty-check after save
        self.win.destroy()

