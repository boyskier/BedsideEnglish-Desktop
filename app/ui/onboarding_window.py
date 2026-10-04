import threading
import tkinter as tk
import webbrowser
from tkinter import messagebox, ttk
from typing import Callable, Optional

import config
from app import api_keys, i18n, telemetry
from app.api import models_fetcher
from app.i18n import t
from app.db.queries import get_setting, set_setting
from app.practice_experience import set_experience
from app.ui import dialogs, theme
from app.ui.practice_experience_widgets import build_experience_cards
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
    """Return ``(step, total, back_step)`` for the Language & Privacy screen.

    No longer the wizard's terminal step (UI-15's practice-experience choice
    now closes it out), so the totals below include that trailing step.
    """
    direct_demo = setup_mode == "demo" and not demo_from_empty_key
    return (1, 2, 0) if direct_demo else (2, 3, 1)


def _experience_step_chrome(setup_mode: str, demo_from_empty_key: bool) -> tuple[int, int, int]:
    """Return ``(step, total, back_step)`` for the practice-experience screen.

    Always the last step; ``back_step`` points at the Language & Privacy
    frame (index 2 in ``self._frames``, regardless of path).
    """
    direct_demo = setup_mode == "demo" and not demo_from_empty_key
    return (2, 2, 2) if direct_demo else (3, 3, 2)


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
        # Landscape, like a desktop setup dialog: the welcome step lays out in
        # two columns so its buttons are on screen without scrolling.
        dialogs.place_window(self.win, parent, 900, 580,
                             scale=self._dpi_scale, min_size=(720, 520))
        self.win.grab_set()
        self.win.protocol("WM_DELETE_WINDOW", self._cancel)

        self._step = 0
        self._setup_mode = "live"
        self._demo_from_empty_key = False
        self._pending_keys: dict[str, str] = {}
        # Replayed only after final opt-in, so onboarding analytics never run
        # ahead of the learner's privacy choice.
        self._reached_steps: set[int] = set()
        # UI-21 completion gate: the demo CTA and the key-finish CTA are two
        # independent buttons that could both be triggered before the first
        # one's `_finish()` returns (e.g. a double-click) — only one may reach
        # `on_complete()`. Released on every failure path so retry stays
        # possible; never released on success (the window is destroyed there).
        self._completing = False
        # UI-21 real key verification (separate from the offline format check
        # `_validate_gemini` already does): NOT_SET until a "Verify"/paste
        # round-trip confirms Gemini actually accepts the key.
        self._gemini_verify_status = models_fetcher.NOT_SET
        self._gemini_verified_value = ""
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
        self._key_vars["GEMINI_API_KEY"].trace_add("write", lambda *_: self._on_gemini_key_changed())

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
            self._build_practice_experience(self._container),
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
        elif self._step == 2:
            self._show_experience_step()
        # Step 3 (practice experience) has no keyboard default: it is a
        # deliberate forced choice, made only by clicking a card (mirrors
        # Android having no default-selected option either).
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

        # Two columns: who/what on the left, the decision on the right. The
        # single stacked column this replaces put both buttons below the fold
        # of a desktop window — a phone layout on a landscape screen.
        cols = tk.Frame(f, bg=p["primary"])
        cols.pack(fill=tk.BOTH, expand=True, padx=int(36 * s), pady=(int(8 * s), int(20 * s)))
        cols.grid_columnconfigure(0, weight=1, uniform="welcome")
        cols.grid_columnconfigure(1, weight=1, uniform="welcome")
        left = tk.Frame(cols, bg=p["primary"])
        left.grid(row=0, column=0, sticky="nsew", padx=(0, int(18 * s)))
        right = tk.Frame(cols, bg=p["primary"])
        right.grid(row=0, column=1, sticky="nsew", padx=(int(18 * s), 0))

        # App mark + wordmark
        brand = tk.Frame(left, bg=p["primary"])
        brand.pack(anchor="w")
        tk.Label(brand, text=t("onboarding.hero_mark", "🩺"), font=theme.font(28),
                 bg=p["primary"], fg=p["on_primary"]).pack(side=tk.LEFT, padx=(0, int(10 * s)))
        tk.Label(brand, text=t("onboarding.app_title", "MedVoiceTrainer"), font=theme.font(22, "bold"),
                 bg=p["primary"], fg=p["on_primary"]).pack(side=tk.LEFT)
        tk.Label(left, text=t("onboarding.app_subtitle",
                              "Medical English speaking practice\nfor your US residency match"),
                 font=theme.font(12), bg=p["primary"], fg=_HERO_SUBTLE,
                 justify=tk.LEFT, wraplength=int(360 * s)).pack(anchor="w", pady=(int(6 * s), 0))

        # Trust badge: answers the silent "does this cost money?" question on
        # the very first screen, before a learner has decided whether to keep
        # reading (spec: waiting until the key step means most who'd bounce on
        # cost concerns have already left).
        tk.Label(left, text="🔒 " + t("onboarding.trust_badge",
                                      "No signup or payment required to try it"),
                 font=theme.font(9, "bold"), bg=p["primary"], fg=_HERO_TEXT).pack(
            anchor="w", pady=(int(10 * s), 0))

        tk.Frame(left, bg=p["primary_bright"], height=1).pack(
            fill=tk.X, pady=int(16 * s))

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
        feat_wrap = tk.Frame(left, bg=p["primary"])
        feat_wrap.pack(fill=tk.X, anchor="w")
        for feat in features:
            icon, _, text = feat.partition("  ")
            if not text:
                icon, text = "", feat
            row = tk.Frame(feat_wrap, bg=p["primary"])
            row.pack(fill=tk.X, pady=int(4 * s))
            tk.Label(row, text=icon, font=theme.font(11), width=3,
                     bg=p["primary"], fg=_HERO_TEXT, anchor="w").pack(side=tk.LEFT, anchor="n")
            tk.Label(row, text=text.strip(), font=theme.font(11),
                     bg=p["primary"], fg=_HERO_TEXT,
                     wraplength=int(330 * s), justify=tk.LEFT,
                     anchor="w").pack(side=tk.LEFT, fill=tk.X)

        # "Why not ChatGPT?" — a compact white card sitting on the hero. A
        # CollapsibleSection is deliberately not reused here: its label uses
        # `p["primary"]` for its own text, which reads as blue-on-blue against
        # this hero background. Always-shown and short instead of collapsible
        # (simpler than re-theming the shared component for a dark surface).
        why_card = tk.Frame(right, bg=p["surface"], highlightthickness=1,
                            highlightbackground=p["primary_bright"])
        why_card.pack(fill=tk.X, pady=(int(4 * s), 0))
        tk.Label(why_card, text=t("onboarding.why_not_chatgpt_title",
                                  "Why not just use ChatGPT's voice mode?"),
                 font=theme.font(10, "bold"), bg=p["surface"], fg="#1f2937",
                 wraplength=int(330 * s), justify=tk.LEFT).pack(
            anchor="w", padx=int(14 * s), pady=(int(10 * s), int(4 * s)))
        tk.Label(why_card, text=t("onboarding.why_not_chatgpt_body",
                                  "A chatbot gives you conversation practice. This app remembers "
                                  "your mistakes across sessions and tests you on them again — "
                                  "confidence-scored feedback instead of automatic praise, cases "
                                  "checked against a reference answer, and errors grouped by your "
                                  "native language. You're not paying for the conversation. "
                                  "You're paying for the part that remembers."),
                 font=theme.font(9), bg=p["surface"], fg=p["text_muted"],
                 wraplength=int(330 * s), justify=tk.LEFT).pack(
            anchor="w", padx=int(14 * s), pady=(0, int(10 * s)))

        # Primary CTA: the zero-key path. It still visits Language & Privacy so
        # a learner never silently inherits somebody else's L1 or telemetry.
        dialogs.button(
            right, "⌨  " + t(
                "onboarding.try_demo", "Try Typed Demo (No mic or API key)"),
            self._start_demo_mode, variant="accent", scale=s, size=12,
        ).pack(fill=tk.X, pady=(int(20 * s), 0), ipady=int(2 * s))

        # Secondary CTA: a white "outline" chip that reads clearly on the hero.
        tk.Button(
            right, text=t("onboarding.get_started", "Get Started with API Key →"),
            font=theme.font(10, "bold"), bg=p["surface"], fg=p["primary"],
            activebackground="#eff6ff", activeforeground=p["primary"],
            relief=tk.FLAT, cursor="hand2", borderwidth=0, highlightthickness=2,
            highlightbackground=p["surface"], highlightcolor=p["accent"],
            padx=int(16 * s), pady=int(8 * s), command=self._start_api_setup,
        ).pack(fill=tk.X, pady=(int(10 * s), 0))

        tk.Label(right, text=t("onboarding.demo_note",
                               "About 3 minutes. Type your replies—no microphone, account, or API "
                               "key. The scripted Demo stays fully local."),
                 font=theme.font(8), bg=p["primary"], fg=_HERO_SUBTLE,
                 wraplength=int(330 * s), justify=tk.LEFT).pack(anchor="w", pady=(int(10 * s), 0))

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
                 wraplength=int(520 * s), justify=tk.LEFT).pack(anchor="w", pady=(0, int(10 * s)))

        # "What's an API key?" — collapsed by default so only the learners who
        # need the definition ever have to read it.
        help_section = CollapsibleSection(
            body, t("onboarding.what_is_api_key_title", "What's an API key?"),
            expanded=False, bg=p["bg"])
        help_section.pack(fill=tk.X, pady=(0, int(12 * s)))
        tk.Label(help_section.body, text=t("onboarding.what_is_api_key_body",
                                           "A personal password that lets this app talk to "
                                           "Google's AI on your behalf. It's free to create, "
                                           "only you can see it, and you can revoke it anytime "
                                           "from Google's own site."),
                 font=theme.font(9), bg=p["bg"], fg=p["text_muted"],
                 wraplength=int(500 * s), justify=tk.LEFT).pack(
            anchor="w", pady=(int(4 * s), 0))

        # Numbered setup steps + the one external link this step needs.
        steps = tk.Frame(body, bg=p["bg"])
        steps.pack(fill=tk.X, pady=(0, int(12 * s)))
        for i, (key, default) in enumerate([
            ("onboarding.setup_step1", "Sign in with your Google account"),
            ("onboarding.setup_step2", 'Click "Create API key" and copy it'),
            ("onboarding.setup_step3", "Paste it below"),
        ], start=1):
            row = tk.Frame(steps, bg=p["bg"])
            row.pack(anchor="w", fill=tk.X, pady=int(2 * s))
            tk.Label(row, text=str(i), font=theme.font(9, "bold"), bg=p["primary"],
                     fg=p["on_primary"], width=2).pack(side=tk.LEFT, padx=(0, int(8 * s)))
            tk.Label(row, text=t(key, default), font=theme.font(9), bg=p["bg"],
                     fg="#374151").pack(side=tk.LEFT)
        dialogs.button(steps, "🌐 " + t("onboarding.open_ai_studio", "Open AI Studio"),
                       lambda: webbrowser.open(GEMINI_KEY_URL), variant="ghost",
                       scale=s, bold=False).pack(anchor="w", pady=(int(6 * s), 0))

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

        entry_row = tk.Frame(card, bg=p["surface"])
        entry_row.pack(anchor="w", fill=tk.X)
        self._gemini_entry = ttk.Entry(entry_row, textvariable=self._key_vars["GEMINI_API_KEY"],
                                       show="*", font=theme.font(11))
        self._gemini_entry.pack(side=tk.LEFT, fill=tk.X, expand=True, ipady=int(3 * s))
        tk.Button(entry_row, text=t("onboarding.paste_button", "📋 Paste"),
                  command=self._paste_gemini_key, font=theme.font(8, "bold"),
                  bg="#e0e7ff", fg="#3730a3", activebackground="#c7d2fe",
                  activeforeground="#312e81", relief=tk.FLAT, cursor="hand2",
                  borderwidth=0, padx=int(8 * s)).pack(side=tk.LEFT, padx=(int(6 * s), 0))

        self._gemini_status = tk.Label(card, text="", font=theme.font(8),
                                       bg=p["surface"], anchor="w")
        self._gemini_status.pack(anchor="w", fill=tk.X, pady=(int(6 * s), 0))

        # Real verification — separate from the offline format check above.
        # The button's label/state IS the status (§spec's core judgment call):
        # no separate progress indicator, the button itself encodes it.
        verify_row = tk.Frame(card, bg=p["surface"])
        verify_row.pack(anchor="w", fill=tk.X, pady=(int(4 * s), 0))
        self._gemini_verify_label = tk.Label(verify_row, text="", font=theme.font(8),
                                             bg=p["surface"], anchor="w")
        self._gemini_verify_label.pack(side=tk.LEFT)
        self._gemini_verify_btn = tk.Button(
            verify_row, text=t("onboarding.verify_button", "Verify"),
            command=self._verify_gemini_key_async, font=theme.font(8, "bold"),
            bg=p["primary"], fg=p["on_primary"], activebackground=p["primary_dark"],
            activeforeground=p["on_primary"], relief=tk.FLAT, cursor="hand2",
            borderwidth=0, padx=int(10 * s), pady=int(3 * s))
        self._gemini_verify_btn.pack(side=tk.RIGHT)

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

        # Trust & cost summary — collapsed detail, one always-visible line.
        tk.Label(body, text="🔒 " + t("onboarding.trust_summary",
                                      "Your key stays on this device only — we never see it."),
                 font=theme.font(8), bg=p["bg"], fg=p["text_muted"],
                 wraplength=int(520 * s), justify=tk.LEFT).pack(
            anchor="w", pady=(int(16 * s), 0))
        trust_section = CollapsibleSection(
            body, t("onboarding.trust_more", "Show more"), expanded=False, bg=p["bg"])
        trust_section.pack(fill=tk.X)
        tk.Label(trust_section.body, text=t("onboarding.trust_detail",
                                            "Your key is written only to this app's local config "
                                            "file, never uploaded anywhere by us. Requests go "
                                            "directly from your computer to Google. Normal daily "
                                            "practice stays within Gemini's free tier for almost "
                                            "every learner — you only need a payment method on "
                                            "file if you turn one on yourself."),
                 font=theme.font(9), bg=p["bg"], fg=p["text_muted"],
                 wraplength=int(500 * s), justify=tk.LEFT).pack(
            anchor="w", pady=(int(4 * s), 0))

        self._refresh_verify_ui()
        return f

    # ── Step 2: Language & privacy ────────────────────────────────────────────

    def _build_language(self, parent: tk.Frame) -> tk.Frame:
        p = theme.PALETTE
        s = self._dpi_scale
        f = tk.Frame(parent, bg=p["bg"])

        step, total, back_step = _language_step_chrome(
            self._setup_mode, self._demo_from_empty_key)
        self._step_header(
            f, step, t("onboarding.lang_title", "Your language & privacy"), total=total)
        # No longer the terminal step (UI-15's practice-experience choice
        # follows), so this is a neutral "Continue" rather than "Finish"/
        # "Start Demo" — those now live on the card that actually closes
        # the wizard.
        self._step_nav(f, back_step, t("onboarding.continue", "Continue →"),
                       self._show_experience_step, next_variant="success")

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

    # ── Step 3: Practice experience (UI-15, forced, no skip) ──────────────────

    def _build_practice_experience(self, parent: tk.Frame) -> tk.Frame:
        p = theme.PALETTE
        s = self._dpi_scale
        f = tk.Frame(parent, bg=p["bg"])

        step, total, back_step = _experience_step_chrome(
            self._setup_mode, self._demo_from_empty_key)
        self._step_header(
            f, step, t("onboarding.experience_title",
                       "What would you like to practice?"), total=total)

        # Only a Back control here — the wizard's terminal action is picking a
        # card below, not a nav button (mirrors Android: this choice is never
        # skippable on first run, so there is no forward button to skip with).
        outer = tk.Frame(f, bg=p["bg"])
        outer.pack(side=tk.BOTTOM, fill=tk.X)
        tk.Frame(outer, bg=p["border"], height=1).pack(fill=tk.X)
        nav = tk.Frame(outer, bg=p["bg"])
        nav.pack(fill=tk.X, padx=int(24 * s), pady=int(14 * s))
        dialogs.button(nav, t("onboarding.back", "← Back"),
                       lambda: self._show_step(back_step), variant="ghost",
                       scale=s, bold=False).pack(side=tk.LEFT)

        sf = ScrollableFrame(f, bg=p["bg"])
        sf.pack(fill=tk.BOTH, expand=True, padx=int(24 * s), pady=int(16 * s))
        body = sf.scrollable_frame

        tk.Label(body, text=t("onboarding.experience_subtitle",
                              "Choose what appears in the app. Your choice can "
                              "be changed anytime in Settings."),
                 font=theme.font(10), bg=p["bg"], fg="#374151",
                 wraplength=int(520 * s), justify=tk.LEFT).pack(
                     anchor="w", pady=(0, int(12 * s)))

        build_experience_cards(body, self._select_practice_experience, scale=s)

        tk.Label(body, text=t("onboarding.experience_footer",
                              "This only changes which features are shown. "
                              "It never deletes your progress."),
                 font=theme.font(8), bg=p["bg"], fg=p["text_muted"],
                 wraplength=int(520 * s), justify=tk.LEFT).pack(
                     anchor="w", pady=(int(12 * s), 0))

        return f

    def _select_practice_experience(self, value: str) -> None:
        # Persisted directly (not staged like keys/language) since this step's
        # own click is the confirmation — there is no separate "Save" action.
        set_experience(value)
        self._finish()

    # ── Helpers ───────────────────────────────────────────────────────────────

    def _on_gemini_key_changed(self) -> None:
        self._validate_gemini()
        self._refresh_verify_ui()

    def _paste_gemini_key(self) -> None:
        """Fill the field from the clipboard and, if the pasted value already
        looks valid, kick off verification immediately — pasting should not
        require one more click than typing-then-tabbing-away does (§spec)."""
        try:
            raw = self.win.clipboard_get()
        except Exception:
            return
        normalized = api_keys.normalize_pasted_gemini_key(raw)
        if not normalized:
            return
        self._key_vars["GEMINI_API_KEY"].set(normalized)
        if api_keys.looks_like_gemini_key(normalized):
            self._verify_gemini_key_async()

    def _verify_gemini_key_async(self) -> None:
        key = self._key_vars["GEMINI_API_KEY"].get().strip()
        if not api_keys.looks_like_gemini_key(key):
            return
        self._gemini_verify_status = models_fetcher.VERIFYING
        self._refresh_verify_ui()

        def worker() -> None:
            result = models_fetcher.verify_and_fetch_models("gemini", key)
            self.win.after(0, lambda: self._on_gemini_key_verified(key, result))

        threading.Thread(target=worker, daemon=True).start()

    def _on_gemini_key_verified(self, submitted_key: str, result) -> None:
        # A stale result belongs to a draft the learner has since edited away
        # from — only trust a result that matches what's in the field now.
        current = self._key_vars["GEMINI_API_KEY"].get().strip()
        if submitted_key != current:
            return
        self._gemini_verify_status = result.status
        self._gemini_verified_value = (
            submitted_key if result.status == models_fetcher.VERIFIED else "")
        self._refresh_verify_ui()

    def _refresh_verify_ui(self) -> None:
        btn = getattr(self, "_gemini_verify_btn", None)
        label = getattr(self, "_gemini_verify_label", None)
        if btn is None or label is None:
            return
        try:
            if not btn.winfo_exists():
                return
        except Exception:
            return
        status = self._gemini_verify_status
        current = self._key_vars["GEMINI_API_KEY"].get().strip()
        if status == models_fetcher.VERIFIED and current != self._gemini_verified_value:
            status = models_fetcher.NOT_SET  # edited after verifying — stale
        if status == models_fetcher.VERIFYING:
            label.config(text=t("onboarding.verifying", "Verifying…"),
                        fg=theme.PALETTE["text_muted"])
            btn.config(text=t("onboarding.verifying", "Verifying…"), state=tk.DISABLED)
        elif status == models_fetcher.VERIFIED:
            label.config(text=t("onboarding.verified", "✓ This key works"), fg="#16a34a")
            btn.config(text=t("onboarding.verified_btn", "✓ Verified"), state=tk.DISABLED)
        elif status == models_fetcher.INVALID_KEY:
            label.config(text=t("onboarding.verify_invalid",
                                "This key was rejected — check it and try again"), fg="#dc2626")
            btn.config(text=t("onboarding.retry_button", "Retry"), state=tk.NORMAL)
        elif status == models_fetcher.ERROR:
            label.config(text=t("onboarding.verify_error",
                                "Could not verify (network issue) — you can still continue"),
                        fg="#b45309")
            btn.config(text=t("onboarding.retry_button", "Retry"), state=tk.NORMAL)
        else:
            label.config(text="", fg=theme.PALETTE["text_muted"])
            can_verify = api_keys.looks_like_gemini_key(current)
            btn.config(text=t("onboarding.verify_button", "Verify"),
                      state=tk.NORMAL if can_verify else tk.DISABLED)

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

    def _show_experience_step(self) -> None:
        """Advance from Language & Privacy to the practice-experience choice."""
        self._step = 3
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
        # Completion gate (§spec): the demo CTA and the key-finish CTA are two
        # independent buttons — only the first to arrive may proceed. Every
        # early-return below releases the gate so a genuine failure stays
        # retryable; the success path never releases it (window is destroyed).
        if getattr(self, "_completing", False):
            return
        self._completing = True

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
                self._completing = False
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
            self._completing = False
            return
        try:
            self._persist_choices()
        except Exception as exc:
            self._completing = False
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
            self._completing = False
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
