import tkinter as tk
import webbrowser
from tkinter import messagebox, ttk
from typing import Callable, Optional

import config
from app import api_keys, i18n, telemetry
from app.i18n import t
from app.db.queries import get_setting, set_setting
from app.ui import dialogs, theme
from app.ui.widgets import CollapsibleSection, ScrollableFrame

GEMINI_KEY_URL = "https://aistudio.google.com/apikey"

# Light-blue tints that read as "text on the brand-blue hero". Kept local (the
# rest of the app's palette is for content on light surfaces, not on primary).
_HERO_TEXT = "#dbeafe"
_HERO_SUBTLE = "#bfdbfe"


def _native_language_for_ui(ui_language: str) -> str:
    """Best fresh-user L1 guess from an explicit UI-language selection.

    English has no matching L1 option, so it deliberately maps to ``other``.
    This is only a provisional default: clicking any L1 radio makes the choice
    explicit and prevents later UI-language changes from overwriting it.
    """
    code = (ui_language or "").strip()
    if code in config.NATIVE_LANGUAGES and code != "other":
        return code
    return "other"


def _initial_native_language(saved_native: str, ui_language: str) -> tuple[str, bool]:
    """Return ``(value, explicit)`` while preserving a valid saved choice."""
    saved = (saved_native or "").strip()
    if saved in config.NATIVE_LANGUAGES:
        return saved, True
    return _native_language_for_ui(ui_language), False


def _gemini_key_state(value: str) -> str:
    """Classify onboarding input as ``empty``, ``valid``, or ``invalid``."""
    key = (value or "").strip()
    if not key:
        return "empty"
    return "valid" if api_keys.looks_like_gemini_key(key) else "invalid"


def _active_key_values() -> dict[str, str]:
    """Preload active keys, including app-managed values not loaded yet."""
    managed = api_keys.managed_key_values()
    return {
        env_name: api_keys.active_key(provider) or managed.get(env_name, "")
        for provider, env_name in api_keys.ENV_NAMES.items()
    }


def _language_step_chrome(setup_mode: str, demo_from_empty_key: bool) -> tuple[int, int, int]:
    """Return ``(step, total, back_step)`` for the shared final screen."""
    direct_demo = setup_mode == "demo" and not demo_from_empty_key
    return (1, 1, 0) if direct_demo else (2, 2, 1)


class OnboardingWindow:
    """First-run wizard with live-key and keyless typed-Demo branches.

    The whole wizard is localizable: a language picker on the welcome screen
    re-renders every step in the chosen language, so a learner whose English is
    still shaky is not blocked by an English-only setup. Keys entered here are
    activated and persisted via :mod:`app.api_keys` (so first-run keys actually
    take effect). Both branches pass through Language & Privacy before starting,
    where anonymous telemetry is an explicit opt-in.
    """

    def __init__(self, parent: tk.Widget, on_complete: Optional[Callable] = None,
                 on_cancel: Optional[Callable] = None):
        self._parent = parent
        self._on_complete = on_complete
        self._on_cancel = on_cancel

        self.win = tk.Toplevel(parent)
        self._dpi_scale = dialogs.dpi_scale(self.win)
        self.win.resizable(True, True)
        dialogs.place_window(self.win, parent, 640, 600,
                             scale=self._dpi_scale, min_size=(560, 520))
        self.win.grab_set()
        self.win.protocol("WM_DELETE_WINDOW", self._cancel)

        self._step = 0
        self._setup_mode = "live"
        self._demo_from_empty_key = False
        self._pending_keys: dict[str, str] = {}
        # Replayed only after final opt-in, so onboarding analytics never run
        # ahead of the learner's privacy choice.
        self._reached_steps: set[int] = set()
        # Vars created once so their values survive a language re-render.
        self._ui_lang_var = tk.StringVar(value=i18n.get_language())
        saved_native = (get_setting("native_language", "") or "").strip()
        initial_native, self._native_language_explicit = _initial_native_language(
            saved_native, self._ui_lang_var.get())
        self._lang_var = tk.StringVar(value=initial_native)
        self._telemetry_var = tk.BooleanVar(
            value=get_setting(
                "telemetry_consent", config.TELEMETRY_DEFAULT_CONSENT
            ) == "granted")
        self._show_keys_var = tk.BooleanVar(value=False)
        active_keys = _active_key_values()
        # Keep the original display values separate from what onboarding owns.
        # An unchanged OS-level secret is usable, but must never be copied into
        # the app-managed .env merely because it appeared in this form.
        self._initial_key_values = dict(active_keys)
        self._key_vars: dict[str, tk.StringVar] = {
            name: tk.StringVar(value=active_keys.get(name, ""))
            for name in api_keys.ENV_NAMES.values()
        }
        self._key_vars["GEMINI_API_KEY"].trace_add("write", lambda *_: self._validate_gemini())

        # One keyboard shortcut per step: Return triggers the step's primary
        # action, so the whole wizard can be completed without the mouse.
        self.win.bind("<Return>", self._on_return_key)
        self.win.bind("<Escape>", self._cancel)

        self._build()

    # ── Build / re-render ─────────────────────────────────────────────────────

    def _build(self) -> None:
        self.win.title(t("onboarding.win_title", "Welcome to MedVoiceTrainer"))
        self._container = tk.Frame(self.win, bg=theme.PALETTE["bg"])
        self._container.pack(fill=tk.BOTH, expand=True)
        self._frames = [
            self._build_welcome(self._container),
            self._build_api_keys(self._container),
            self._build_language(self._container),
        ]
        self._show_step(self._step)
        self._validate_gemini()

    def _rebuild(self) -> None:
        """Tear down and rebuild every step in the currently active UI language."""
        try:
            self._container.destroy()
        except Exception:
            pass
        self._build()

    def _on_ui_lang_change(self, code: str) -> None:
        if code == i18n.get_language():
            return
        self._ui_lang_var.set(code)
        if not self._native_language_explicit:
            self._lang_var.set(_native_language_for_ui(code))
        i18n.set_language(code)
        self._rebuild()

    def _on_return_key(self, _event=None) -> str:
        """Respect the focused control before using the step's default action."""
        try:
            focused = self.win.focus_get()
            widget_class = focused.winfo_class() if focused is not None else ""
        except Exception:
            focused = None
            widget_class = ""

        # Enter on a focused button/check/radio should activate that control,
        # not silently advance the wizard. This includes API-key help and the
        # privacy opt-in checkbox.
        if widget_class in {
            "Button", "TButton", "Checkbutton", "TCheckbutton",
            "Radiobutton", "TRadiobutton",
        } and callable(getattr(focused, "invoke", None)):
            focused.invoke()
            return "break"

        # Combobox class handling has already accepted/opened its selection by
        # the time this toplevel binding runs. Do not turn that same keypress
        # into an unrelated page transition.
        if widget_class in {"TCombobox", "Listbox", "Text"}:
            return "break"

        if self._step == 0:
            self._start_demo_mode()
        elif self._step == 1:
            self._save_keys_and_next()
        else:
            self._finish()
        return "break"

    # ── Step 0: Welcome ───────────────────────────────────────────────────────

    def _build_welcome(self, parent: tk.Frame) -> tk.Frame:
        p = theme.PALETTE
        s = self._dpi_scale
        sf = ScrollableFrame(parent, bg=p["primary"])
        f = sf.scrollable_frame

        # Language picker, top-right — localizes the whole wizard up front.
        lang_bar = tk.Frame(f, bg=p["primary"])
        lang_bar.pack(fill=tk.X, padx=int(16 * s), pady=(int(12 * s), 0))
        tk.Label(lang_bar, text=t("onboarding.globe_emoji", "🌐"), bg=p["primary"],
                 fg=_HERO_SUBTLE, font=theme.font(11)).pack(side=tk.RIGHT, padx=(int(6 * s), 0))
        self._build_ui_lang_combo(lang_bar).pack(side=tk.RIGHT)

        # App mark + wordmark
        tk.Label(f, text=t("onboarding.hero_mark", "🩺"), font=theme.font(36),
                 bg=p["primary"], fg=p["on_primary"]).pack(pady=(int(20 * s), int(2 * s)))
        tk.Label(f, text=t("onboarding.app_title", "MedVoiceTrainer"), font=theme.font(23, "bold"),
                 bg=p["primary"], fg=p["on_primary"]).pack()
        tk.Label(f, text=t("onboarding.app_subtitle",
                           "Medical English speaking practice\nfor your US residency match"),
                 font=theme.font(12), bg=p["primary"], fg=_HERO_SUBTLE,
                 justify=tk.CENTER, wraplength=int(460 * s)).pack(pady=(int(6 * s), 0))

        tk.Frame(f, bg=p["primary_bright"], height=1).pack(
            fill=tk.X, padx=int(70 * s), pady=int(20 * s))

        # Feature list: an aligned icon column keeps the eye on one axis while
        # scanning what the app actually does. The localized strings embed the
        # icon ("🎙  Real-time …"), so split the leading glyph off here rather
        # than churning every locale file.
        features = [
            t("onboarding.feat_voice", "🎙  Real-time English conversation with an AI patient"),
            t("onboarding.feat_scores", "📊  Per-session scores for grammar, fluency & reasoning"),
            t("onboarding.feat_srs", "🔁  Automatic error tracking with spaced-repetition review"),
            t("onboarding.feat_cases", "📝  Cases tailored for OSCE / OET / interviews"),
        ]
        feat_wrap = tk.Frame(f, bg=p["primary"])
        feat_wrap.pack(padx=int(70 * s), anchor="center")
        for feat in features:
            icon, _, text = feat.partition("  ")
            if not text:
                icon, text = "", feat
            row = tk.Frame(feat_wrap, bg=p["primary"])
            row.pack(fill=tk.X, pady=int(4 * s))
            tk.Label(row, text=icon, font=theme.font(11), width=3,
                     bg=p["primary"], fg=_HERO_TEXT, anchor="w").pack(side=tk.LEFT)
            tk.Label(row, text=text.strip(), font=theme.font(11),
                     bg=p["primary"], fg=_HERO_TEXT,
                     wraplength=int(400 * s), justify=tk.LEFT,
                     anchor="w").pack(side=tk.LEFT, fill=tk.X)

        # Primary CTA: the zero-key path. It still visits Language & Privacy so
        # a learner never silently inherits somebody else's L1 or telemetry.
        dialogs.button(
            f, "⌨  " + t(
                "onboarding.try_demo", "Try Typed Demo (No mic or API key)"),
            self._start_demo_mode, variant="accent", scale=s, size=12,
        ).pack(pady=(int(26 * s), 0), ipadx=int(10 * s), ipady=int(2 * s))

        # Secondary CTA: a white "outline" chip that reads clearly on the hero.
        tk.Button(
            f, text=t("onboarding.get_started", "Get Started with API Key →"),
            font=theme.font(10, "bold"), bg=p["surface"], fg=p["primary"],
            activebackground="#eff6ff", activeforeground=p["primary"],
            relief=tk.FLAT, cursor="hand2", borderwidth=0, highlightthickness=2,
            highlightbackground=p["surface"], highlightcolor=p["accent"],
            padx=int(16 * s), pady=int(8 * s), command=self._start_api_setup,
        ).pack(pady=(int(12 * s), 0))

        tk.Label(f, text=t("onboarding.demo_note",
                           "Type your replies—no microphone, account, or API key. "
                           "The scripted Demo stays fully local."),
                 font=theme.font(8), bg=p["primary"], fg=_HERO_SUBTLE,
                 wraplength=int(380 * s), justify=tk.CENTER).pack(pady=(int(10 * s), int(20 * s)))

        return sf

    def _build_ui_lang_combo(self, parent: tk.Widget) -> ttk.Combobox:
        codes = list(config.UI_LANGUAGES.keys())
        names = [config.UI_LANGUAGES[c] for c in codes]
        var = tk.StringVar(value=config.UI_LANGUAGES.get(i18n.get_language(),
                                                          config.UI_LANGUAGES["en"]))
        cb = ttk.Combobox(parent, textvariable=var, values=names,
                          state="readonly", width=20)

        def _on_select(_evt=None):
            chosen = var.get()
            for c in codes:
                if config.UI_LANGUAGES[c] == chosen:
                    self._on_ui_lang_change(c)
                    break

        cb.bind("<<ComboboxSelected>>", _on_select)
        return cb

    # ── Shared step chrome (header banner + progress) ─────────────────────────

    def _step_header(self, parent: tk.Frame, step: int, title: str,
                     total: int = 2) -> None:
        """Brand-blue banner with a branch-aware step counter and progress bar."""
        p = theme.PALETTE
        s = self._dpi_scale
        header = tk.Frame(parent, bg=p["primary"])
        header.pack(fill=tk.X)

        tk.Label(header, text=t("onboarding.step_counter", "Step {step} of {total}",
                                step=step, total=total),
                 font=theme.font(8, "bold"), bg=p["primary"], fg=_HERO_SUBTLE).pack(
                     anchor="w", padx=int(24 * s), pady=(int(14 * s), 0))
        tk.Label(header, text=title, font=theme.font(15, "bold"),
                 bg=p["primary"], fg=p["on_primary"]).pack(
                     anchor="w", padx=int(24 * s), pady=(int(2 * s), int(12 * s)))

        # Language-neutral progress: two flat segments, filled up to the
        # current step.
        bar = tk.Frame(header, bg=p["primary"])
        bar.pack(fill=tk.X, padx=int(24 * s), pady=(0, int(14 * s)))
        for i in range(1, total + 1):
            seg = tk.Frame(bar, height=int(4 * s),
                           bg=(p["accent"] if i <= step else p["primary_dark"]))
            seg.pack(side=tk.LEFT, fill=tk.X, expand=True,
                     padx=(0 if i == 1 else int(6 * s), 0))

    def _step_nav(self, parent: tk.Frame, back_step: int, next_text: str,
                  next_cmd, next_variant: str = "primary",
                  hint: str | None = None) -> tk.Frame:
        """Shared bottom nav: ghost Back on the left, colored primary on the
        right, and an optional reassurance hint between them."""
        s = self._dpi_scale
        p = theme.PALETTE
        outer = tk.Frame(parent, bg=p["bg"])
        outer.pack(side=tk.BOTTOM, fill=tk.X)
        tk.Frame(outer, bg=p["border"], height=1).pack(fill=tk.X)
        nav = tk.Frame(outer, bg=p["bg"])
        nav.pack(fill=tk.X, padx=int(24 * s), pady=int(14 * s))
        dialogs.button(nav, t("onboarding.back", "← Back"),
                       lambda: self._show_step(back_step), variant="ghost",
                       scale=s, bold=False).pack(side=tk.LEFT)
        dialogs.button(nav, next_text, next_cmd, variant=next_variant,
                       scale=s).pack(side=tk.RIGHT)
        if hint:
            tk.Label(nav, text=hint, font=theme.font(8), bg=p["bg"],
                     fg=p["text_muted"], wraplength=int(280 * s),
                     justify=tk.RIGHT).pack(side=tk.RIGHT, padx=(0, int(12 * s)))
        return nav

    def _card(self, parent: tk.Widget, **pack_kwargs) -> tk.Frame:
        """A white, hairline-bordered card — groups one decision per surface."""
        p = theme.PALETTE
        s = self._dpi_scale
        card = tk.Frame(parent, bg=p["surface"], highlightthickness=1,
                        highlightbackground=p["border"],
                        padx=int(16 * s), pady=int(14 * s))
        card.pack(fill=tk.X, **pack_kwargs)
        return card

    # ── Step 1: API key (60-second flow) ──────────────────────────────────────

    def _build_api_keys(self, parent: tk.Frame) -> tk.Frame:
        p = theme.PALETTE
        s = self._dpi_scale
        f = tk.Frame(parent, bg=p["bg"])

        self._step_header(f, 1, t("onboarding.keys_title", "Add your free API key"))
        self._step_nav(f, 0, t("onboarding.save_continue", "Save & Continue →"),
                       self._save_keys_and_next,
                       hint=t("onboarding.keys_nav_hint",
                              "No key? Continue with the free Demo."))

        sf = ScrollableFrame(f, bg=p["bg"])
        sf.pack(fill=tk.BOTH, expand=True, padx=int(24 * s), pady=int(16 * s))
        body = sf.scrollable_frame

        tk.Label(body, text=t("onboarding.keys_intro",
                              "MedVoiceTrainer runs on your own Google Gemini key — one free "
                              "key powers both the AI voice and your feedback. You can change "
                              "this anytime in Preferences."),
                 font=theme.font(10), bg=p["bg"], fg="#374151",
                 wraplength=int(520 * s), justify=tk.LEFT).pack(anchor="w", pady=(0, int(12 * s)))

        # Primary: Gemini — the one decision on this step, so it gets a card.
        card = self._card(body)
        tk.Label(card, text=t("onboarding.gemini_label",
                              "Google Gemini API Key  (recommended — the only key you need)"),
                 font=theme.font(10, "bold"), bg=p["surface"], fg="#1f2937",
                 wraplength=int(500 * s), justify=tk.LEFT).pack(anchor="w")
        tk.Label(card, text=t("onboarding.gemini_hint",
                              "Free at aistudio.google.com — powers the AI patient voice and "
                              "post-session feedback."),
                 font=theme.font(8), bg=p["surface"], fg=p["text_muted"],
                 wraplength=int(500 * s), justify=tk.LEFT).pack(anchor="w", pady=(int(2 * s), int(6 * s)))
        self._gemini_entry = ttk.Entry(card, textvariable=self._key_vars["GEMINI_API_KEY"],
                                       show="*", font=theme.font(11))
        self._gemini_entry.pack(anchor="w", fill=tk.X, ipady=int(3 * s))

        status_row = tk.Frame(card, bg=p["surface"])
        status_row.pack(anchor="w", fill=tk.X, pady=(int(6 * s), 0))
        self._gemini_status = tk.Label(status_row, text="", font=theme.font(8),
                                       bg=p["surface"], anchor="w")
        self._gemini_status.pack(side=tk.LEFT)
        tk.Button(status_row, text=t("onboarding.get_free_key",
                                     "📋 How to get a free key (60 sec)"),
                  font=theme.font(8, "bold"), bg="#e0e7ff", fg="#3730a3",
                  activebackground="#c7d2fe", activeforeground="#312e81",
                  relief=tk.FLAT, cursor="hand2", borderwidth=0,
                  highlightthickness=2, highlightbackground="#e0e7ff",
                  highlightcolor=p["primary_bright"],
                  padx=int(8 * s), pady=int(3 * s),
                  command=self._show_key_help).pack(side=tk.RIGHT)

        ttk.Checkbutton(body, text=t("onboarding.show_keys", "Show keys"),
                        variable=self._show_keys_var,
                        command=self._toggle_key_visibility).pack(anchor="w", pady=(int(8 * s), 0))

        # Optional providers live behind a disclosure — most first-run users
        # should never even have to read about them.
        section = CollapsibleSection(
            body, t("onboarding.optional_keys",
                    "Optional — only if you prefer these providers"),
            expanded=False, bg=p["bg"])
        section.pack(fill=tk.X, pady=(int(14 * s), 0))
        for env_name, label_key, label_def, hint_key, hint_def in [
            ("ANTHROPIC_API_KEY", "onboarding.anthropic_label", "Anthropic (Claude) API Key",
             "onboarding.anthropic_hint", "Premium post-session feedback analysis (optional)."),
            ("OPENAI_API_KEY", "onboarding.openai_label", "OpenAI API Key",
             "onboarding.openai_hint", "Only if you use OpenAI Realtime voice (optional)."),
        ]:
            tk.Label(section.body, text=t(label_key, label_def), font=theme.font(9),
                     bg=p["bg"], fg=p["text_muted"],
                     wraplength=int(520 * s), justify=tk.LEFT).pack(anchor="w", pady=(int(8 * s), 0))
            entry = ttk.Entry(section.body, textvariable=self._key_vars[env_name],
                              show="*")
            entry.pack(anchor="w", fill=tk.X, pady=(int(2 * s), 0))

        return f

    # ── Step 2: Language & privacy ────────────────────────────────────────────

    def _build_language(self, parent: tk.Frame) -> tk.Frame:
        p = theme.PALETTE
        s = self._dpi_scale
        f = tk.Frame(parent, bg=p["bg"])

        demo_mode = self._setup_mode == "demo"
        step, total, back_step = _language_step_chrome(
            self._setup_mode, self._demo_from_empty_key)
        final_text = (
            "⌨  " + t(
                "onboarding.start_demo", "Start Typed Demo →")
            if demo_mode else
            t("onboarding.done", "Finish Setup →")
        )
        self._step_header(
            f, step, t("onboarding.lang_title", "Your language & privacy"), total=total)
        self._step_nav(f, back_step, final_text, self._finish,
                       next_variant="success")

        sf = ScrollableFrame(f, bg=p["bg"])
        sf.pack(fill=tk.BOTH, expand=True, padx=int(24 * s), pady=int(16 * s))
        body = sf.scrollable_frame

        card = self._card(body)
        tk.Label(card, text=t("onboarding.native_q", "Your native language"),
                 font=theme.font(10, "bold"), bg=p["surface"], fg="#1f2937",
                 wraplength=int(500 * s), justify=tk.LEFT).pack(anchor="w")
        tk.Label(card, text=t("onboarding.native_hint",
                              "Lets us analyze L1-interference errors (mistakes shaped by your "
                              "first language) more precisely."),
                 font=theme.font(8), bg=p["surface"], fg=p["text_muted"],
                 wraplength=int(500 * s), justify=tk.LEFT).pack(anchor="w", pady=(0, int(8 * s)))

        lang_frame = tk.Frame(card, bg=p["surface"])
        lang_frame.pack(anchor="w")
        # Radio buttons sit on the white card, not the gray page background.
        style = ttk.Style(self.win)
        style.configure("Onboarding.TRadiobutton", background=p["surface"])
        style.map("Onboarding.TRadiobutton", background=[("active", p["surface"])])
        # Two columns so eight languages don't push the Done button off-screen.
        codes = list(config.NATIVE_LANGUAGES.keys())
        for idx, code in enumerate(codes):
            ttk.Radiobutton(lang_frame, text=config.NATIVE_LANGUAGES[code],
                            variable=self._lang_var, value=code,
                            command=self._mark_native_language_explicit,
                            style="Onboarding.TRadiobutton",
                            ).grid(row=idx // 2, column=idx % 2, sticky="w",
                                   padx=(0, int(24 * s)), pady=int(2 * s))

        # Anonymous telemetry is off until the learner explicitly checks this.
        consent = self._card(body, pady=(int(12 * s), 0))
        style.configure("OnboardingCard.TCheckbutton", background=p["surface"])
        style.map("OnboardingCard.TCheckbutton", background=[("active", p["surface"])])
        ttk.Checkbutton(consent, text=t("onboarding.telemetry_label",
                                        "Share anonymous usage stats to support this free project"),
                        variable=self._telemetry_var,
                        style="OnboardingCard.TCheckbutton").pack(anchor="w")
        tk.Label(consent, text=t("onboarding.telemetry_hint",
                                 "Anonymous product events only (random app ID, app/OS version, "
                                 "country, language, feature use, duration, and aggregate scores). "
                                 "Never audio, transcripts, messages, or API keys. Turn off anytime."),
                 font=theme.font(9), bg=p["surface"], fg=p["text_muted"],
                 wraplength=int(470 * s), justify=tk.LEFT).pack(
                     anchor="w", padx=(int(20 * s), 0), pady=(int(2 * s), 0))

        return f

    # ── Key help dialog ───────────────────────────────────────────────────────

    def _show_key_help(self) -> None:
        p = theme.PALETTE
        dlg = tk.Toplevel(self.win)
        dlg.title(t("onboarding.key_help_title", "Get a free Google Gemini key"))
        dpi_scale = dialogs.dpi_scale(dlg)

        dlg.resizable(True, True)
        dialogs.place_window(dlg, self.win, 460, 380, scale=dpi_scale)
        dlg.grab_set()

        # Shared branded banner — same header every popup uses.
        dialogs.banner(dlg, dpi_scale,
                       t("onboarding.key_help_title", "Get a free Google Gemini key"))

        sf = ScrollableFrame(dlg, bg=p["surface"])
        sf.pack(fill=tk.BOTH, expand=True)
        body = sf.scrollable_frame

        tk.Label(body, text=t("onboarding.key_help_body",
                             "1. Go to aistudio.google.com and sign in with your Google account\n"
                             "2. Click 'Get API key'\n3. Click 'Create API key'\n"
                             "4. Copy the generated key\n"
                             "5. Paste it into the Gemini key field in this window\n\n"
                             "The free tier is plenty for daily practice."),
                 font=theme.font(10), bg=p["surface"], fg=p["text"], justify=tk.LEFT,
                 wraplength=int(400 * dpi_scale)).pack(
                     anchor="w", padx=int(20 * dpi_scale), pady=(int(14 * dpi_scale), 0))

        # Free-tier clarity: a soft amber note card.
        note = tk.Frame(body, bg="#fffbeb", highlightthickness=1,
                        highlightbackground="#fde68a")
        note.pack(fill=tk.X, padx=int(20 * dpi_scale), pady=(int(12 * dpi_scale), 0))
        tk.Label(note,
                 text=t("onboarding.free_tier_note",
                         "Free tier covers normal daily practice at $0 cost to you. "
                         "Gemini's free-tier rate limits mean pauses are possible in very long "
                         "sessions — for most learners this is never an issue."),
                 font=theme.font(9), bg="#fffbeb", fg="#92400e", justify=tk.LEFT,
                 wraplength=int(390 * dpi_scale)).pack(
                     anchor="w", padx=int(10 * dpi_scale), pady=int(8 * dpi_scale))
        dialogs.button(body, t("onboarding.key_open_site", "🌐 Open aistudio.google.com"),
                       lambda: webbrowser.open(GEMINI_KEY_URL),
                       variant="primary", scale=dpi_scale).pack(pady=int(18 * dpi_scale))

    # ── Helpers ───────────────────────────────────────────────────────────────

    def _validate_gemini(self) -> None:
        widget = getattr(self, "_gemini_status", None)
        if widget is None:
            return
        try:
            if not widget.winfo_exists():
                return
        except Exception:
            return
        val = self._key_vars["GEMINI_API_KEY"].get().strip()
        if not val:
            widget.config(
                text=t(
                    "onboarding.keys_skip_hint",
                    "Leave blank to continue in the typed Demo—no mic or API key.",
                ),
                fg=theme.PALETTE["text_muted"],
            )
        elif api_keys.looks_like_gemini_key(val):
            widget.config(text=t("onboarding.key_validated", "✓ Key format looks valid"),
                          fg="#16a34a")
        else:
            widget.config(text=t("onboarding.key_invalid", "Key is empty or not a valid format"),
                          fg="#b45309")

    def _toggle_key_visibility(self) -> None:
        show = self._show_keys_var.get()
        for entry in _find_all_entries(self.win):
            try:
                entry.config(show="" if show else "*")
            except Exception:
                pass

    def _show_step(self, step: int) -> None:
        for i, frame in enumerate(self._frames):
            if i == step:
                frame.place(relx=0, rely=0, relwidth=1, relheight=1)
                frame.lift()
            else:
                frame.place_forget()
        self._step = step
        self._reached_steps.add(step)
        if step == 1:
            # Land the cursor in the one field this step is about.
            try:
                self._gemini_entry.focus_set()
            except Exception:
                pass

    def _start_api_setup(self) -> None:
        self._setup_mode = "live"
        self._demo_from_empty_key = False
        self._show_step(1)

    def _show_language_step(self, mode: str) -> None:
        """Render the last step with branch-specific progress, Back, and CTA."""
        self._setup_mode = mode
        self._step = 2
        self._rebuild()

    def _mark_native_language_explicit(self) -> None:
        self._native_language_explicit = True

    def _save_keys_and_next(self) -> None:
        gemini_value = self._key_vars["GEMINI_API_KEY"].get().strip()
        key_state = _gemini_key_state(gemini_value)
        if key_state == "invalid":
            # A warning beneath the field is not enough if Continue still saves
            # the bad token. Keep the learner here until they fix or clear it.
            self._validate_gemini()
            try:
                self._gemini_entry.focus_set()
                self._gemini_entry.selection_range(0, tk.END)
            except Exception:
                pass
            return

        # Keep keys in memory until the learner confirms Language & Privacy.
        # Closing the wizard from the final step must remain a true no-save
        # cancellation, including no writes to the app-managed .env file.
        initial_values = getattr(self, "_initial_key_values", {})
        self._pending_keys = {
            name: value
            for name, var in self._key_vars.items()
            if (value := var.get().strip())
            and value != str(initial_values.get(name, "") or "").strip()
        }
        if key_state == "valid":
            self._demo_from_empty_key = False
            self._show_language_step("live")
        else:
            self._demo_from_empty_key = True
            self._show_language_step("demo")

    def _persist_choices(self) -> None:
        """Save language + telemetry choices, but not completion state."""
        set_setting("native_language", self._lang_var.get())
        ui_lang = self._ui_lang_var.get()
        set_setting("ui_language", ui_lang)
        i18n.set_language(ui_lang)
        telemetry.set_consent(self._telemetry_var.get())

    def _abort_failed_startup(self, exc: Exception) -> None:
        """Report a failed main-UI hand-off and terminate the hidden app root.

        The completion flag is deliberately absent at this point, so the next
        launch returns to setup instead of leaving a half-built background app.
        """
        try:
            telemetry.track_error("onboarding_startup", exc)
        except Exception:
            pass
        try:
            messagebox.showerror(
                t("common.error_title", "Error"),
                t(
                    "onboarding.startup_error",
                    "MedVoiceTrainer could not finish opening the app. "
                    "Please restart it to try setup again.",
                ),
                parent=self.win,
            )
        except Exception:
            pass

        try:
            parent_top = self._parent.winfo_toplevel()
        except Exception:
            parent_top = self._parent
        try:
            self.win.grab_release()
        except Exception:
            pass
        try:
            self.win.destroy()
        except Exception:
            pass
        try:
            if parent_top is not self.win:
                parent_top.destroy()
        except Exception:
            pass

    def _show_preparing(self, is_demo: bool) -> None:
        """Keep a reassuring hand-off visible while the main UI is assembled."""
        p = theme.PALETTE
        try:
            self.win.unbind("<Return>")
            self.win.unbind("<Escape>")
            self.win.protocol("WM_DELETE_WINDOW", lambda: None)
            self.win.configure(cursor="watch")
            self._container.destroy()

            handoff = tk.Frame(self.win, bg=p["primary"])
            handoff.pack(fill=tk.BOTH, expand=True)
            center = tk.Frame(handoff, bg=p["primary"])
            center.place(relx=0.5, rely=0.48, anchor=tk.CENTER)
            tk.Label(
                center,
                text=t("onboarding.hero_mark", "✚"),
                font=theme.font(36),
                bg=p["primary"],
                fg=p["on_primary"],
            ).pack(pady=(0, int(12 * self._dpi_scale)))
            tk.Label(
                center,
                text=t(
                    "onboarding.preparing_demo" if is_demo
                    else "onboarding.preparing_live",
                    "Preparing your first practice…" if is_demo
                    else "Opening your practice dashboard…",
                ),
                font=theme.font(16, "bold"),
                bg=p["primary"],
                fg=p["on_primary"],
            ).pack()
            tk.Label(
                center,
                text=t(
                    "onboarding.preparing_hint",
                    "This usually takes just a moment.",
                ),
                font=theme.font(10),
                bg=p["primary"],
                fg=_HERO_TEXT,
            ).pack(pady=(int(7 * self._dpi_scale), 0))
            # Paint the hand-off before the intentionally synchronous main-window
            # construction begins; otherwise the learner sees the desktop flash.
            self.win.update_idletasks()
        except Exception:
            # The transition treatment must never prevent a successful finish.
            pass

    def _finish(self) -> None:
        is_demo = self._setup_mode == "demo"
        keyless_fallback = self._demo_from_empty_key
        # Defense in depth for callers/tests that reach the final step without a
        # valid live key. The normal UI prevents this in _save_keys_and_next.
        pending_keys = getattr(self, "_pending_keys", {})
        newly_added = [
            env_name
            for provider, env_name in api_keys.ENV_NAMES.items()
            if str(pending_keys.get(env_name, "") or "").strip()
            and not api_keys.active_key(provider)
        ]
        try:
            has_pending_key = any(
                str(value or "").strip() for value in pending_keys.values()
            )
            if has_pending_key and not api_keys.apply_and_persist(
                    pending_keys, source="onboarding", track_event=False):
                messagebox.showerror(
                    t("onboarding.key_save_error_title", "Could not save API key"),
                    t(
                        "onboarding.key_save_error_body",
                        "MedVoiceTrainer could not write its .env file. Check that "
                        "the app folder is writable, then try again.",
                    ),
                    parent=self.win,
                )
                return
            if not is_demo:
                if api_keys.voice_key_missing("gemini"):
                    is_demo = True
                    keyless_fallback = True
            if is_demo:
                set_setting("voice_backend", "demo")
                set_setting("feedback_backend", "demo")
            else:
                set_setting("voice_backend", "gemini")
                set_setting("feedback_backend", "gemini")
        except Exception:
            messagebox.showerror(
                t("onboarding.key_save_error_title", "Could not save API key"),
                t(
                    "onboarding.key_save_error_body",
                    "MedVoiceTrainer could not write its .env file. Check that "
                    "the app folder is writable, then try again.",
                ),
                parent=self.win,
            )
            return
        try:
            self._persist_choices()
        except Exception as exc:
            self._abort_failed_startup(exc)
            return

        # Build and reveal the real application before committing onboarding as
        # complete.  If construction raises, the hidden root is torn down and
        # the absent flag makes the wizard retry on the next launch.
        self._show_preparing(is_demo)
        try:
            if self._on_complete:
                self._on_complete()
            set_setting("onboarding_complete", "true")
        except Exception as exc:
            self._abort_failed_startup(exc)
            return

        try:
            # Consent and completion are now committed and the main UI exists,
            # so replay privacy-safe funnel events collected during the wizard.
            api_keys.track_keys_added(newly_added, "onboarding")
            for step in sorted(getattr(self, "_reached_steps", ())):
                telemetry.track("onboarding_step", step=step)
            telemetry.track("onboarding_complete", demo=is_demo,
                            keyless_fallback=keyless_fallback,
                            native_language=self._lang_var.get())
        except Exception:
            pass
        try:
            self.win.destroy()
        except Exception:
            pass

    def _start_demo_mode(self) -> None:
        self._demo_from_empty_key = False
        self._pending_keys = {}
        self._show_language_step("demo")

    def _cancel(self, _event=None) -> None:
        """Exit first-run setup without saving choices or marking it complete."""
        try:
            parent_top = self._parent.winfo_toplevel()
        except Exception:
            parent_top = None
        try:
            self.win.grab_release()
        except Exception:
            pass
        try:
            self.win.destroy()
        except Exception:
            pass
        if self._on_cancel:
            self._on_cancel()
        elif parent_top is not None:
            # MainWindow does not need special wiring: closing mandatory first-
            # run setup exits cleanly and the wizard returns on the next launch.
            try:
                parent_top.destroy()
            except Exception:
                pass


def _find_all_entries(widget: tk.Widget) -> list:
    """Recursively collect Entry/TEntry widgets under ``widget``."""
    found = []
    for child in widget.winfo_children():
        try:
            class_name = child.winfo_class().lower()
            if "entry" in class_name:
                found.append(child)
        except Exception:
            pass
        found.extend(_find_all_entries(child))
    return found
