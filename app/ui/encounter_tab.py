import json
import os
import random
import tkinter as tk
from app.ui import theme
from tkinter import ttk
from typing import Optional

import config
from app.db import queries
from app.i18n import t
from app.ui.session_base import SessionBase
from app.ui.presentation_soap_sheet import (
    has_presentation_soap,
    show_presentation_soap_sheet,
)
from app.analysis.prompt_builder import (
    LISTENING_ACCENTS,
    SPEECH_CLARITY_STYLES,
    assign_complexity_modifier,
    build_patient_prompt,
    listening_accent_instruction,
    speech_clarity_instruction,
)
from app.analysis.coverage import (
    CoverageTracker, build_guided_script, supports_history_coverage,
)
from app.analysis import coverage_engine
from app.ui.live_checklist import LiveChecklistCard
from app.ui.open_book_session_mixin import OpenBookSessionMixin


def _native_language_code() -> str:
    try:
        return queries.get_setting("native_language", config.DEFAULT_NATIVE_LANGUAGE)
    except Exception:
        return config.DEFAULT_NATIVE_LANGUAGE


def _case_matches_language(case: dict, lang: str) -> bool:
    """Hide L1-specific cases that don't apply to the learner's first language.

    A case may declare `requires_native_language` (shown only for that L1) or
    `exclude_native_languages` (hidden for those L1s). Cases with neither field
    are language-neutral and always shown.
    """
    requires = case.get("requires_native_language")
    if requires and requires != lang:
        return False
    if lang in (case.get("exclude_native_languages") or []):
        return False
    return True


def _load_cases() -> dict[str, list[dict]]:
    """Returns {system: [case_dict, ...]}, filtered to the learner's L1."""
    lang = _native_language_code()
    cases: dict[str, list[dict]] = {}
    for system in config.CASE_SYSTEMS:
        system_dir = os.path.join(config.CASES_DIR, system)
        if not os.path.isdir(system_dir):
            continue
        case_list = []
        for fname in sorted(os.listdir(system_dir)):
            if fname.endswith(".json"):
                try:
                    with open(os.path.join(system_dir, fname), encoding="utf-8") as f:
                        case = json.load(f)
                except Exception:
                    continue
                if _case_matches_language(case, lang):
                    case_list.append(case)
        if case_list:
            cases[system] = case_list
    return cases


def _load_eval(template_name: str) -> Optional[dict]:
    path = os.path.join(config.EVAL_DIR, f"{template_name}.json")
    if os.path.exists(path):
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    return None


DIFFICULTIES = ["all", "beginner", "intermediate", "advanced"]


def _system_display_labels() -> dict[str, str]:
    """Return learner-facing labels while keeping case-folder keys internal.

    Body-system labels are copied verbatim from the Android upstream
    (ENCOUNTER_SYSTEM_LABELS) rather than re-worded, so a learner switching
    devices sees the same catalogue. See PARITY_LEDGER.md CON-01.
    """
    return {
        "foundations": t("enc.system_foundations", "Beginner foundations"),
        "drills": t("enc.system_drills", "Communication drills"),
        "chart_drills": t("enc.system_chart_drills", "Chart & handover drills"),
        "cardio": t("enc.system_cardio", "Cardiovascular"),
        "gi": t("enc.system_gi", "GI / Abdominal"),
        "pulm": t("enc.system_pulm", "Pulmonary"),
        "neuro": t("enc.system_neuro", "Neurology"),
        "endo": t("enc.system_endo", "Endocrinology"),
        "nephro": t("enc.system_nephro", "Nephrology"),
        "hemato": t("enc.system_hemato", "Hematology & Oncology"),
        "rheum": t("enc.system_rheum", "Rheumatology"),
        "id": t("enc.system_id", "Infectious Disease"),
        "allergy": t("enc.system_allergy", "Allergy & Immunology"),
        "em": t("enc.system_em", "Emergency Medicine"),
        "gs": t("enc.system_gs", "General Surgery"),
        "ortho": t("enc.system_ortho", "Orthopedic Surgery"),
        "ns": t("enc.system_ns", "Neurosurgery"),
        "cs": t("enc.system_cs", "Cardiothoracic Surgery"),
        "ps": t("enc.system_ps", "Plastic Surgery"),
        "urology": t("enc.system_urology", "Urology"),
        "obgyn": t("enc.system_obgyn", "Obstetrics & Gynecology"),
        "peds": t("enc.system_peds", "Pediatrics"),
        "psych": t("enc.system_psych", "Psychiatry"),
        "derm": t("enc.system_derm", "Dermatology"),
        "opht": t("enc.system_opht", "Ophthalmology"),
        "ent": t("enc.system_ent", "Otolaryngology (ENT)"),
        "pmr": t("enc.system_pmr", "Physical Medicine & Rehab"),
        "fm": t("enc.system_fm", "Family Medicine"),
    }


def _difficulty_display_labels() -> dict[str, str]:
    return {
        "all": t("enc.difficulty_all", "All levels"),
        "beginner": t("enc.difficulty_beginner", "Beginner"),
        "intermediate": t("enc.difficulty_intermediate", "Intermediate"),
        "advanced": t("enc.difficulty_advanced", "Advanced"),
    }


def _case_display_label(case: dict) -> str:
    """Build a concise case name without exposing internal JSON identifiers."""
    if case.get("id") == "warmup_chat":
        title = t("enc.warmup_case_title", "Casual warm-up conversation")
    else:
        title = str(
            case.get("chief_complaint") or case.get("title") or "Practice case"
        ).strip()
    if title:
        title = title[0].upper() + title[1:]
    patient = str(case.get("patient_name") or "").strip()
    return f"{title} — {patient}" if patient else title

# Patient register dial (#4): how colloquial/slangy the simulated patient is.
# Maps the display label to the PATIENT_REGISTER_MODIFIERS key in prompt_builder.
REGISTER_OPTIONS = {
    "Clinical (default)": "clinical",
    "Everyday language": "everyday",
    "Heavy slang & idioms": "slang",
}

# Patient behaviour selector — clinical tracks only (drills/foundations hide it).
# Keys must match COMPLEXITY_MODIFIER_MAP in prompt_builder + "random"/"none".
BEHAVIOR_OPTIONS = {
    "🎲 Random (exam simulation)": "random",
    "✨ None (clean encounter)":   "none",
    "😰 Hidden worry (e.g. cancer fear)": "hidden_worry",
    "🔡 Low health literacy":      "low_literacy",
    "😠 Defensive & anxious":      "defensive",
    "😶 Yes-patient (nods along)": "yes_patient",
}

AFFECT_OPTIONS = {
    "Neutral": "neutral",
    "Anxious": "anxious",
    "Frustrated": "frustrated",
    "Embarrassed": "embarrassed",
}

PERSONALITY_OPTIONS = {
    "Typical": "typical",
    "Talkative": "talkative",
    "Quiet": "quiet",
    "Skeptical": "skeptical",
}

# Provider-valid voices used to expose the same speaker-variation challenge as
# Survival English without coupling the two tabs to each other.
BACKEND_VOICES = {
    "gemini": ["Puck", "Charon", "Kore", "Fenrir", "Aoede"],
    "openai": [
        "marin", "cedar", "alloy", "ash", "ballad", "coral", "echo",
        "sage", "shimmer", "verse",
    ],
}

# Systems that use persona_override or coaching_mode — behaviour selector hidden.
_NON_CLINICAL_SYSTEMS = {"foundations", "drills", "chart_drills"}


def _has_chart_material(case: Optional[dict]) -> bool:
    return bool(case and (case.get("clinical_chart") or case.get("chart_task")))


class EncounterTab(OpenBookSessionMixin, SessionBase):
    SHOW_PHASE_TRACKER = True

    def __init__(self, parent: ttk.Notebook, dev_mode: bool = False):
        self.frame = tk.Frame(parent, bg=theme.PALETTE["bg"])
        super().__init__(self.frame, dev_mode=dev_mode)
        self.mode = "encounter"
        self._all_cases = _load_cases()
        self._tracker = CoverageTracker()
        # UI-18 Live Checklist Card — rules for the current case's
        # learning_objectives, evaluated against the same tracker the
        # existing "Stuck? Question idea" hints already keep live.
        self._objective_rules: list[coverage_engine.ObjectiveRule] = []
        self._checklist_card: Optional[LiveChecklistCard] = None
        self._gs_steps: list[dict] = []
        self._gs_index = 0
        # UI-28: search-across-catalog + saved-case tags (favorite/todo/difficult).
        from app.analysis import encounter_case_tags
        self._case_tags = encounter_case_tags.load()
        self._active_tag_filter: Optional[str] = None
        self._search_index = None  # built lazily on first search
        self._search_after_id: Optional[str] = None
        self._build_ui()

    def _phase_tracker_enabled(self) -> bool:
        if self.current_case is None:
            # Session UI is built before the initial picker selection.
            return super()._phase_tracker_enabled()
        return (
            super()._phase_tracker_enabled()
            and supports_history_coverage(self.current_case)
            and not _has_chart_material(self.current_case)
            and not self.current_case.get("coaching_mode")
            and not self.current_case.get("no_score")
        )

    def _build_ui(self) -> None:
        # UI-28: search box + saved-case tag filter chips + result count,
        # above the System/Case/Difficulty selector it narrows down.
        self._build_case_browser_row(self.frame)

        # Selector row
        selector = tk.Frame(self.frame, bg="#f9fafb", relief=tk.FLAT, bd=0, highlightbackground="#e5e7eb", highlightthickness=1)
        selector.pack(fill=tk.X, padx=6, pady=4)
        self._selector_frame = selector

        tk.Label(selector, text=t("enc.system", "Practice focus:"), bg="#f9fafb", font=("Segoe UI", 10)).grid(row=0, column=0, padx=8, pady=6, sticky="w")
        self._system_labels = _system_display_labels()
        self._system_keys_by_label = {
            label: key for key, label in self._system_labels.items()
        }
        self._system_var = tk.StringVar()
        self._system_cb = ttk.Combobox(selector, textvariable=self._system_var, width=20, state="readonly")
        self._system_cb["values"] = [
            self._system_labels.get(key, key) for key in self._all_cases
        ]
        self._system_cb.grid(row=0, column=1, padx=4, pady=6)
        self._system_cb.bind("<<ComboboxSelected>>", self._on_system_change)

        tk.Label(selector, text=t("enc.case", "Case:"), bg="#f9fafb", font=("Segoe UI", 10)).grid(row=0, column=2, padx=8, pady=6, sticky="w")
        self._case_var = tk.StringVar()
        self._case_cb = ttk.Combobox(selector, textvariable=self._case_var, width=30, state="readonly")
        selector.columnconfigure(3, weight=1)
        self._case_cb.grid(row=0, column=3, padx=4, pady=6, sticky="ew")
        self._case_cb.bind("<<ComboboxSelected>>", self._on_case_change)

        tk.Label(selector, text=t("enc.difficulty", "Difficulty:"), bg="#f9fafb", font=("Segoe UI", 10)).grid(row=0, column=4, padx=8, pady=6, sticky="w")
        self._difficulty_labels = _difficulty_display_labels()
        self._difficulty_keys_by_label = {
            label: key for key, label in self._difficulty_labels.items()
        }
        self._diff_var = tk.StringVar(value=self._difficulty_labels["all"])
        self._diff_cb = ttk.Combobox(
            selector, textvariable=self._diff_var,
            values=[self._difficulty_labels[key] for key in DIFFICULTIES],
            width=12, state="readonly",
        )
        self._diff_cb.grid(row=0, column=5, padx=4, pady=6)
        self._diff_cb.bind("<<ComboboxSelected>>", self._on_difficulty_change)

        # UI-13 · Content-issue report entry point (also reachable from the
        # UI-28 search results list's ⋮ context menu, §_build_case_browser_row).
        ttk.Button(selector, text=t("content_report.entry_btn", "⚑"), width=3,
                  command=self._report_current_case).grid(row=0, column=6,
                                                          padx=(0, 8), pady=6)

        # UI-28: tag the *currently selected* case (favorite/do later/difficult).
        self._tag_row = tk.Frame(selector, bg="#f9fafb")
        self._tag_row.grid(row=0, column=7, padx=(0, 8), pady=6)
        self._build_tag_toggle_buttons(self._tag_row)

        # Personalised review launcher (uses the user's own past corrections)
        self._review_btn = ttk.Button(
            selector, text=t("enc.my_mistakes", "🎯 My Mistakes"), command=self._start_review
        )
        # The same action is always available in the sidebar footer. Keeping a
        # second copy in this already-dense selector row squeezed the case name
        # and showed a disabled action during the very first session.

        # Everything past the core System/Case/Difficulty row folds away behind a
        # single disclosure line, so a newcomer sees only the essentials until
        # they open "Options & practice aids".
        from app.ui.widgets import CollapsibleSection
        self._options_section = CollapsibleSection(
            selector, t("enc.options_section", "⚙ Options & practice aids"),
            expanded=False, bg="#f9fafb", on_toggle=self._on_options_toggle,
        )
        self._options_section.grid(row=1, column=0, columnspan=7, sticky="ew",
                                   padx=8, pady=(0, 4))
        opts = self._options_section.body

        # Beginner scaffold: guided script. Open Book (UI-02) is no longer a
        # per-session checkbox here — like Android, it is offered via its own
        # control-row chip whenever a case has a diagnosis to reveal, gated by
        # the Preferences default (or by having been briefed pre-visit).
        aids_row = tk.Frame(opts, bg="#f9fafb")
        aids_row.pack(fill=tk.X, anchor="w", pady=(0, 6))
        # UI-20 Appendix C: `guided_mode_enabled` seeds this per-session
        # checkbox's initial state from a Preferences default — the learner
        # can still flip it off for one session either way.
        self._guided_var = tk.BooleanVar(
            value=queries.get_setting("guided_mode_enabled", "false") == "true")
        ttk.Checkbutton(
            aids_row, text=t("enc.guided_script", "🧭 Guided script — read model questions step by step"),
            variable=self._guided_var, command=self._refresh_aid_panels,
        ).pack(side=tk.LEFT)
        self._chart_var = tk.BooleanVar(value=False)
        ttk.Checkbutton(
            aids_row, text=t("encounter.chart_panel_label", "🗂 Chart panel"),
            variable=self._chart_var, command=self._refresh_aid_panels,
        ).pack(side=tk.LEFT, padx=(18, 0))
        # Power-user patient-simulation dials are hidden by default so a newcomer
        # sees only System/Case/Difficulty; this reveals register/behaviour/mood.
        self._advanced_var = tk.BooleanVar(value=False)
        ttk.Checkbutton(
            aids_row,
            text=t("enc.advanced", "⚙ Advanced patient options (register · behaviour · mood)"),
            variable=self._advanced_var, command=self._sync_advanced_rows,
        ).pack(side=tk.LEFT, padx=(18, 0))

        # Patient register dial (standard patient cases only; ignored for drills
        # and gentle beginner coaching cases).
        # The dial rows below are packed/unpacked on demand by
        # _sync_advanced_rows (they start hidden), so no geometry call here.
        self._register_row = register_row = tk.Frame(opts, bg="#f9fafb")
        tk.Label(register_row, text=t("enc.register_label", "🗣 Patient register:"), bg="#f9fafb",
                 font=("Segoe UI", 10)).pack(side=tk.LEFT, padx=(0, 6))
        self._register_var = tk.StringVar(value="Clinical (default)")
        self._register_cb = ttk.Combobox(
            register_row, textvariable=self._register_var, state="readonly",
            values=list(REGISTER_OPTIONS.keys()), width=22,
        )
        self._register_cb.pack(side=tk.LEFT)
        tk.Label(register_row, text=t("encounter.register_dial_explanation", "(how casual/slangy the patient talks — trains listening)"),
                 bg="#f9fafb", font=("Segoe UI", 8), foreground="#6b7280").pack(side=tk.LEFT, padx=8)

        # Patient behaviour dial — clinical tracks only (hidden for foundations/drills
        # which use coaching_mode or persona_override and ignore modifiers anyway).
        self._behavior_row = tk.Frame(opts, bg="#f9fafb")
        tk.Label(self._behavior_row, text=t("enc.behaviour_label", "🎭 Patient behaviour:"), bg="#f9fafb",
                 font=("Segoe UI", 10)).pack(side=tk.LEFT, padx=(0, 6))
        self._behavior_var = tk.StringVar(value="🎲 Random (exam simulation)")
        self._behavior_cb = ttk.Combobox(
            self._behavior_row, textvariable=self._behavior_var, state="readonly",
            values=list(BEHAVIOR_OPTIONS.keys()), width=28,
        )
        self._behavior_cb.pack(side=tk.LEFT)
        tk.Label(self._behavior_row,
                 text=t("encounter.behavior_dial_explanation", "(which patient challenge appears — Random keeps it unpredictable like a real exam)"),
                 bg="#f9fafb", font=("Segoe UI", 8), foreground="#6b7280").pack(side=tk.LEFT, padx=8)

        self._sp_profile_row = tk.Frame(opts, bg="#f9fafb")
        tk.Label(self._sp_profile_row, text=t("enc.profile_label", "Patient profile:"), bg="#f9fafb",
                 font=("Segoe UI", 10)).pack(side=tk.LEFT, padx=(0, 6))
        self._affect_var = tk.StringVar(value="Neutral")
        self._affect_cb = ttk.Combobox(
            self._sp_profile_row, textvariable=self._affect_var, state="readonly",
            values=list(AFFECT_OPTIONS.keys()), width=14,
        )
        self._affect_cb.pack(side=tk.LEFT, padx=(0, 6))
        self._personality_var = tk.StringVar(value="Typical")
        self._personality_cb = ttk.Combobox(
            self._sp_profile_row, textvariable=self._personality_var, state="readonly",
            values=list(PERSONALITY_OPTIONS.keys()), width=14,
        )
        self._personality_cb.pack(side=tk.LEFT)
        tk.Label(
            self._sp_profile_row,
            text=t("encounter.profile_dial_explanation", "(emotion and communication style for standardized patient practice)"),
            bg="#f9fafb", font=("Segoe UI", 8), foreground="#6b7280",
        ).pack(side=tk.LEFT, padx=8)

        # The same listening controls as Survival English, adapted to the
        # patient role. Unlike behaviour/mood, these also apply to foundations
        # and drills so beginner cases can practise realistic patient speech.
        self._listening_row = tk.Frame(opts, bg="#eef2ff", relief=tk.FLAT, bd=0, highlightbackground="#e5e7eb", highlightthickness=1)
        challenge_row = tk.Frame(self._listening_row, bg="#eef2ff")
        challenge_row.pack(fill=tk.X)
        tk.Label(
            challenge_row, text=t("survival.listening_label", "Listening challenge:"),
            bg="#eef2ff", font=("Segoe UI", 9, "bold"), foreground="#3730a3",
        ).pack(side=tk.LEFT, padx=(8, 6), pady=4)

        tk.Label(challenge_row, text=t("survival.accent_label", "Accent"),
                 bg="#eef2ff", font=("Segoe UI", 9)).pack(side=tk.LEFT, padx=(4, 2))
        self._accent_random_label = t("survival.accent_random", "Random")
        self._accent_labels = {self._accent_random_label: "random"}
        for key, (name, _) in LISTENING_ACCENTS.items():
            self._accent_labels[name] = key
        self._accent_var = tk.StringVar(value=LISTENING_ACCENTS["us"][0])
        self._accent_cb = ttk.Combobox(
            challenge_row, textvariable=self._accent_var, state="readonly", width=16,
            values=list(self._accent_labels.keys()),
        )
        self._accent_cb.pack(side=tk.LEFT, padx=(0, 8), pady=4)

        tk.Label(challenge_row, text=t("survival.style_label", "Delivery"),
                 bg="#eef2ff", font=("Segoe UI", 9)).pack(side=tk.LEFT, padx=(4, 2))
        self._style_labels = {
            name: key for key, (name, _) in SPEECH_CLARITY_STYLES.items()
        }
        self._style_var = tk.StringVar(value=SPEECH_CLARITY_STYLES["clear"][0])
        self._style_cb = ttk.Combobox(
            challenge_row, textvariable=self._style_var, state="readonly", width=22,
            values=list(self._style_labels.keys()),
        )
        self._style_cb.pack(side=tk.LEFT, padx=(0, 8), pady=4)

        tk.Label(challenge_row, text=t("survival.pace_label", "Pace"),
                 bg="#eef2ff", font=("Segoe UI", 9)).pack(side=tk.LEFT, padx=(4, 2))
        self._pace_labels = {
            t("survival.pace_default", "App default"): None,
            t("survival.pace_slow", "Slow"): "slow",
            t("survival.pace_normal", "Normal"): "normal",
            t("survival.pace_fast", "Fast"): "fast",
            t("survival.pace_challenge", "Challenge (busy native)"): "challenge",
        }
        default_pace = t("survival.pace_default", "App default")
        self._pace_var = tk.StringVar(value=default_pace)
        self._pace_cb = ttk.Combobox(
            challenge_row, textvariable=self._pace_var, state="readonly", width=20,
            values=list(self._pace_labels.keys()),
        )
        self._pace_cb.pack(side=tk.LEFT, padx=(0, 8), pady=4)
        self._vary_voice_var = tk.BooleanVar(value=False)
        self._vary_voice_cb = tk.Checkbutton(
            challenge_row, text=t("survival.vary_voice", "Vary AI voice"),
            variable=self._vary_voice_var, bg="#eef2ff", font=("Segoe UI", 9),
        )
        self._vary_voice_cb.pack(side=tk.LEFT, padx=4)

        # Case info strip — difficulty badge, time limit, and learning objective
        # so students can preview a case before clicking Start.
        self._case_info_var = tk.StringVar(value="")
        tk.Label(
            selector, textvariable=self._case_info_var,
            font=("Segoe UI", 9), bg="#f9fafb", foreground="#4b5563",
            anchor="w", wraplength=700,
        ).grid(row=2, column=0, columnspan=7, sticky="ew", padx=8, pady=(0, 4))

        # Session area
        session_container = tk.Frame(self.frame)
        session_container.pack(fill=tk.BOTH, expand=True)
        self._session_container = session_container

        # Shown in place of the case browser + selector while a session runs.
        self._live_header = tk.Frame(self.frame, bg="#f9fafb", highlightbackground="#e5e7eb",
                                     highlightthickness=1)
        self._live_header_var = tk.StringVar(value="")
        tk.Label(self._live_header, textvariable=self._live_header_var,
                 font=("Segoe UI", 10, "bold"), bg="#f9fafb", fg="#111827",
                 anchor="w").pack(side=tk.LEFT, fill=tk.X, expand=True, padx=10, pady=6)
        self._build_session_ui(session_container)
        self._build_listening_speed_row()
        # Right column: OB + GS panels (vertical paned, added to _aids_paned when enabled)
        self._right_aids_paned = ttk.PanedWindow(self._aids_paned, orient=tk.VERTICAL)
        self._build_chart_panel()
        self._build_guided_panel()

        if self._system_cb["values"]:
            self._system_cb.current(0)
            self._on_system_change()

        # Now that the session UI (incl. Phrase Helper) exists, reflect the
        # initially-selected case (the first _on_case_change ran before build).
        self.refresh_phrase_helper()
        self._sync_warmup_aids_visibility()

        # UI-14's English-first intro used to fire here on tab-open (400ms
        # after build). UI-18 supersedes that trigger: the intro is now shown
        # at session-start time, and only when there is no live mic to carry
        # the Opening Scaffold card's inline framing instead — see
        # SessionBase._maybe_show_opening_scaffold.

    # ── UI-28: search across the catalog + saved-case tag filters ──────────────

    def _build_case_browser_row(self, parent: tk.Widget) -> None:
        from app.i18n import t
        row = tk.Frame(parent, bg="#f9fafb", relief=tk.FLAT, bd=0,
                        highlightbackground="#e5e7eb", highlightthickness=1)
        row.pack(fill=tk.X, padx=6, pady=(4, 0))
        self._case_browser_row = row

        search_row = tk.Frame(row, bg="#f9fafb")
        search_row.pack(fill=tk.X, padx=8, pady=(6, 2))
        tk.Label(search_row, text="🔍", bg="#f9fafb", font=("Segoe UI", 10)).pack(side=tk.LEFT)
        self._search_var = tk.StringVar()
        search_entry = ttk.Entry(search_row, textvariable=self._search_var)
        search_entry.pack(side=tk.LEFT, fill=tk.X, expand=True, padx=(4, 4))
        search_entry.bind("<KeyRelease>", self._on_search_key)
        clear_btn = tk.Label(search_row, text="✕", bg="#f9fafb", fg="#6b7280",
                              font=("Segoe UI", 9), cursor="hand2")
        clear_btn.pack(side=tk.LEFT)
        clear_btn.bind("<Button-1>", lambda _e: self._clear_search())

        self._result_count_var = tk.StringVar(value="")
        tk.Label(row, textvariable=self._result_count_var, bg="#f9fafb",
                 font=("Segoe UI", 8), fg="#6b7280", anchor="w").pack(
            fill=tk.X, padx=8, pady=(0, 2))

        chip_row = tk.Frame(row, bg="#f9fafb")
        chip_row.pack(fill=tk.X, padx=8, pady=(0, 6))
        tk.Label(chip_row, text=t("enc.saved_cases", "My saved cases:"), bg="#f9fafb",
                 font=("Segoe UI", 8, "bold"), fg="#6b7280").pack(side=tk.LEFT, padx=(0, 6))
        from app.analysis import encounter_case_tags as ect
        self._tag_filter_chips: dict[Optional[str], tk.Label] = {}
        for tag, label in [
            (None, t("enc.tag_filter_all", "All")),
            (ect.FAVORITE, t("enc.tag_favorite", "★ Favorites")),
            (ect.TODO, t("enc.tag_todo", "⏰ Do later")),
            (ect.DIFFICULT, t("enc.tag_difficult", "⚠ Marked difficult")),
        ]:
            chip = tk.Label(chip_row, text=label, bg="#e5e7eb", fg="#374151",
                             font=("Segoe UI", 8), padx=8, pady=2, cursor="hand2")
            chip.pack(side=tk.LEFT, padx=(0, 4))
            chip.bind("<Button-1>", lambda _e, tg=tag: self._set_tag_filter(tg))
            self._tag_filter_chips[tag] = chip
        self._refresh_tag_filter_chips()

    def _build_tag_toggle_buttons(self, parent: tk.Widget) -> None:
        from app.i18n import t
        from app.analysis import encounter_case_tags as ect
        self._case_tag_buttons: dict[str, tk.Label] = {}
        for tag, icon in [(ect.FAVORITE, "★"), (ect.TODO, "⏰"), (ect.DIFFICULT, "⚠")]:
            btn = tk.Label(parent, text=icon, bg="#f9fafb", fg="#9ca3af",
                            font=("Segoe UI", 12), cursor="hand2", padx=3)
            btn.pack(side=tk.LEFT)
            btn.bind("<Button-1>", lambda _e, tg=tag: self._toggle_current_case_tag(tg))
            self._case_tag_buttons[tag] = btn
        self._refresh_case_tag_buttons()

    def _refresh_tag_filter_chips(self) -> None:
        for tag, chip in self._tag_filter_chips.items():
            active = tag == self._active_tag_filter
            chip.config(bg="#2563eb" if active else "#e5e7eb",
                        fg="#ffffff" if active else "#374151")

    def _refresh_case_tag_buttons(self) -> None:
        if not hasattr(self, "_case_tag_buttons"):
            return
        case_id = (self.current_case or {}).get("id") if self.current_case else None
        active_tags = self._case_tags.get(case_id, set()) if case_id else set()
        for tag, btn in self._case_tag_buttons.items():
            btn.config(fg="#f59e0b" if tag in active_tags else "#9ca3af")

    def _toggle_current_case_tag(self, tag: str) -> None:
        if not self.current_case:
            return
        from app.analysis import encounter_case_tags as ect
        case_id = self.current_case.get("id")
        if not case_id:
            return
        self._case_tags = ect.toggle(self._case_tags, case_id, tag)
        ect.save(self._case_tags)
        self._refresh_case_tag_buttons()
        if self._active_tag_filter is not None:
            # The current case may have just dropped out of the active filter.
            self._apply_case_filters()
        else:
            self._populate_case_combo(self._current_filtered_cases(), preserve_selection=True)

    def _set_tag_filter(self, tag: Optional[str]) -> None:
        self._active_tag_filter = None if tag == self._active_tag_filter else tag
        self._refresh_tag_filter_chips()
        self._apply_case_filters()

    def _on_search_key(self, event=None) -> None:
        if self._search_after_id is not None:
            try:
                self.frame.after_cancel(self._search_after_id)
            except Exception:
                pass
        self._search_after_id = self.frame.after(200, self._apply_case_filters)

    def _clear_search(self) -> None:
        self._search_var.set("")
        self._apply_case_filters()

    def _build_search_index(self):
        from app.analysis.encounter_case_search import (
            EncounterCaseSearchIndex, EncounterSearchDocument,
        )
        docs = {}
        for system, cases in self._all_cases.items():
            for case in cases:
                case_id = case.get("id")
                if not case_id:
                    continue
                objectives = case.get("learning_objectives")
                description = " ".join(objectives) if isinstance(objectives, list) else str(objectives or "")
                docs[case_id] = EncounterSearchDocument(
                    title=str(case.get("chief_complaint") or ""),
                    description=description,
                    diagnosis=str(case.get("chief_complaint") or ""),
                    keywords="", specialty=system,
                )
        return EncounterCaseSearchIndex(docs)

    def _current_filtered_cases(self) -> list[dict]:
        """The list `_apply_case_filters` would compute right now, without
        touching any widget — used when a tag toggle needs the list but the
        active tag filter didn't change (so a full refilter isn't needed)."""
        system = self._selected_system_key()
        cases = list(self._all_cases.get(system, []))
        diff = self._selected_difficulty_key()
        if diff != "all":
            cases = [c for c in cases if c.get("difficulty") == diff]
        return cases

    def _apply_case_filters(self) -> None:
        """UI-28's single filter pipeline: search (catalog-wide) OR
        system+difficulty (existing selector), then the saved-tag chip."""
        query = self._search_var.get().strip() if hasattr(self, "_search_var") else ""
        if query:
            if self._search_index is None:
                self._search_index = self._build_search_index()
            scores = self._search_index.scores(query)
            by_id = {
                c.get("id"): c
                for cases in self._all_cases.values() for c in cases
                if c.get("id")
            }
            ordered_ids = sorted(scores, key=lambda cid: -scores[cid])
            cases = [by_id[cid] for cid in ordered_ids if cid in by_id]
            total = sum(len(v) for v in self._all_cases.values())
        else:
            cases = self._current_filtered_cases()
            total = len(self._all_cases.get(self._selected_system_key(), []))

        if self._active_tag_filter is not None:
            cases = [c for c in cases
                     if self._active_tag_filter in self._case_tags.get(c.get("id"), set())]

        if hasattr(self, "_result_count_var"):
            self._result_count_var.set(
                t("enc.result_count", "{visible} of {total} cases",
                  visible=len(cases), total=total))
        self._populate_case_combo(cases)

    def _case_label_with_tags(self, case: dict) -> str:
        label = _case_display_label(case)
        active = self._case_tags.get(case.get("id"), set())
        if not active:
            return label
        from app.analysis import encounter_case_tags as ect
        icons = "".join(
            {"favorite": "★", "todo": "⏰", "difficult": "⚠"}[tag]
            for tag in [ect.FAVORITE, ect.TODO, ect.DIFFICULT] if tag in active
        )
        return f"{icons} {label}"

    def _on_system_change(self, event=None) -> None:
        self._diff_var.set(self._difficulty_labels["all"])
        if hasattr(self, "_search_var"):
            self._search_var.set("")  # picking a system leaves catalog-wide search
        self._apply_case_filters()
        self._sync_advanced_rows()

    def _selected_system_key(self) -> str:
        value = self._system_var.get()
        return self._system_keys_by_label.get(value, value)

    def _selected_difficulty_key(self) -> str:
        value = self._diff_var.get()
        return self._difficulty_keys_by_label.get(value, value)

    def _on_options_toggle(self, expanded: bool) -> None:
        """Keep the nested dials consistent when the Options section folds."""
        self._sync_advanced_rows()

    def _sync_advanced_rows(self) -> None:
        """Show the patient-simulation dials only when the user opts into
        Advanced options (and the Options section is open). Behaviour & mood
        additionally apply to clinical tracks only (drills/foundations use
        coaching_mode/persona_override and ignore these modifiers anyway), so
        they stay hidden there even when expanded.

        The four dial rows live inside the collapsible Options body and are
        packed on demand; re-packing in a fixed order (register → behaviour →
        profile → listening) keeps their vertical order stable across toggles.
        """
        section_open = getattr(self, "_options_section", None)
        section_open = section_open.expanded if section_open else True
        advanced = section_open and bool(self._advanced_var.get())
        clinical = self._selected_system_key() not in _NON_CLINICAL_SYSTEMS

        for row in (self._register_row, self._behavior_row,
                    self._sp_profile_row, self._listening_row):
            row.pack_forget()

        if advanced:
            self._register_row.pack(fill=tk.X, anchor="w", pady=(0, 6))
        if advanced and clinical:
            self._behavior_row.pack(fill=tk.X, anchor="w", pady=(0, 6))
            self._sp_profile_row.pack(fill=tk.X, anchor="w", pady=(0, 6))
        demo_backend = (
            not self.dev_mode
            and queries.get_setting("voice_backend", "gemini") == "demo"
        )
        if advanced and not demo_backend:
            self._listening_row.pack(fill=tk.X, pady=(0, 6))

    def _build_listening_speed_row(self) -> None:
        """Mirror the shared exact-speed control inside Advanced options."""
        row = tk.Frame(self._listening_row, bg="#eef2ff")
        row.pack(fill=tk.X, padx=8, pady=(0, 5))
        tk.Label(
            row, text=t("survival.guaranteed_speed", "Guaranteed audio speed"),
            bg="#eef2ff", font=("Segoe UI", 9),
        ).pack(side=tk.LEFT, padx=(0, 3))
        ttk.Scale(
            row, from_=0.5, to=2.5, orient=tk.HORIZONTAL,
            variable=self._speed_var, length=190,
            command=self._on_playback_speed_change,
        ).pack(side=tk.LEFT, padx=(0, 3))
        self._encounter_speed_value_label = tk.Label(
            row, text=f"{self._current_playback_speed():.2f}x", bg="#eef2ff",
            font=("Segoe UI", 9, "bold"), foreground="#3730a3", width=7,
        )
        self._encounter_speed_value_label.pack(side=tk.LEFT, padx=(0, 10))
        self._speed_value_labels.append(self._encounter_speed_value_label)
        self._listening_status_var = tk.StringVar(value=t(
            "survival.accent_note",
            "Speed is exact; accent and delivery depend on the voice provider.",
        ))
        tk.Label(
            row, textvariable=self._listening_status_var, bg="#eef2ff",
            font=("Segoe UI", 8, "italic"), foreground="#6b7280",
            anchor="w", justify=tk.LEFT,
        ).pack(side=tk.LEFT, padx=4)

    def _on_session_running_changed(self, running: bool) -> None:
        """Freeze setup and prompt-shaping controls while the encounter is live."""
        state = tk.DISABLED if running else "readonly"
        for widget in (
            self._system_cb, self._case_cb, self._diff_cb,
            self._register_cb, self._behavior_cb, self._affect_cb,
            self._personality_cb, self._accent_cb, self._style_cb, self._pace_cb,
        ):
            widget.config(state=state)
        self._review_btn.config(state=tk.DISABLED if running else tk.NORMAL)
        self._vary_voice_cb.config(state=tk.DISABLED if running else tk.NORMAL)
        self._sync_advanced_rows()
        self._sync_setup_area(running)

    def _sync_setup_area(self, running: bool) -> None:
        """Give the live conversation the screen.

        The case search, saved-case chips and selector rows are setup — and
        they are frozen while a session runs anyway. Left stacked above the
        transcript they took over half of a laptop screen's height, so during
        a session they collapse into one "Now practicing" line and come back
        when it ends.
        """
        browser = getattr(self, "_case_browser_row", None)
        selector = getattr(self, "_selector_frame", None)
        container = getattr(self, "_session_container", None)
        header = getattr(self, "_live_header", None)
        if None in (browser, selector, container, header):
            return
        if running:
            from app.i18n import t
            case = self.current_case or {}
            label = _case_display_label(case) if case else ""
            self._live_header_var.set(
                t("enc.now_practicing", "Now practicing: {case}", case=label)
                if label else "")
            browser.pack_forget()
            selector.pack_forget()
            header.pack(fill=tk.X, padx=6, pady=4, before=container)
        else:
            header.pack_forget()
            browser.pack(fill=tk.X, padx=6, pady=(4, 0), before=container)
            selector.pack(fill=tk.X, padx=6, pady=4, before=container)

    def _on_speed_plan_changed(self, plan) -> None:
        if hasattr(self, "_encounter_speed_value_label"):
            self._encounter_speed_value_label.config(
                text=f"{plan.requested:.2f}x" + (" !" if plan.experimental else ""),
                foreground="#b45309" if plan.experimental else "#3730a3",
            )
        if not hasattr(self, "_listening_status_var"):
            return
        if plan.experimental:
            note = t(
                "survival.experimental_speed_note",
                "Above 1.5x is an experimental extreme challenge and may sound less natural.",
                threshold=1.5,
            )
        elif self._active_voice_backend == "openai":
            note = t(
                "survival.openai_native_speed_note",
                "OpenAI uses server speed up to 1.5x; any remainder is applied locally.",
                native=1.5,
            )
        else:
            note = t(
                "survival.gemini_buffered_speed_note",
                "Gemini audio is pitch-preserving stretched as it streams with a short low-latency buffer.",
            )
        self._listening_status_var.set(note)

    def _on_difficulty_change(self, event=None) -> None:
        if hasattr(self, "_search_var"):
            self._search_var.set("")
        self._apply_case_filters()

    def _populate_case_combo(self, cases: list[dict], preserve_selection: bool = False) -> None:
        labels = [self._case_label_with_tags(case) for case in cases]
        self._case_cb["values"] = labels
        previous_id = (self.current_case or {}).get("id") if preserve_selection else None
        self._case_cb_cases = cases
        if labels:
            index = 0
            if previous_id is not None:
                for i, case in enumerate(cases):
                    if case.get("id") == previous_id:
                        index = i
                        break
            self._case_cb.current(index)
            self._on_case_change()
        else:
            self._case_var.set("")
            self.current_case = None
            self.current_eval = None
            self._refresh_case_tag_buttons()

    def _on_case_change(self, event=None) -> None:
        idx = self._case_cb.current()
        if idx < 0 or not hasattr(self, "_case_cb_cases"):
            return
        self.current_case = self._case_cb_cases[idx]
        eval_template = self.current_case.get("eval_template", "history_taking")
        self.current_eval = _load_eval(eval_template)
        self._refresh_case_tag_buttons()
        if hasattr(self, "_chart_var"):
            self._chart_var.set(_has_chart_material(self.current_case))
        self._sync_phase_bar_visibility()
        self.refresh_phrase_helper()
        self._sync_warmup_aids_visibility()
        self._tracker.reset(self.current_case)
        self._refresh_aid_panels()
        self._update_case_info()

    def _sync_phase_bar_visibility(self) -> None:
        if not hasattr(self, "_phase_frame") or self._phase_frame is None:
            return
        hide = not self._phase_tracker_enabled()
        # ``winfo_ismapped`` is false while MainWindow deliberately keeps its
        # root withdrawn during onboarding, even when the widget is still pack-
        # managed. Inspect the geometry manager so preselected warm-ups stay
        # hidden after the root is finally revealed.
        managed = bool(self._phase_frame.winfo_manager())
        if hide and managed:
            self._phase_frame.pack_forget()
        elif not hide and not managed:
            self._phase_frame.pack(side=tk.TOP, fill=tk.X, padx=6, pady=(4, 2),
                                   before=self._session_paned)
        help_btn = getattr(self, "_help_continue_btn", None)
        if help_btn is not None:
            help_mapped = bool(help_btn.winfo_manager())
            if hide and help_mapped:
                help_btn.pack_forget()
            elif not hide and not help_mapped:
                help_btn.pack(side=tk.RIGHT, padx=6, pady=6)

    def _sync_warmup_aids_visibility(self) -> None:
        """Remove the clinical checklist from the no-pressure welcome chat."""
        if not hasattr(self, "_left_aids_paned"):
            return
        panes = set(self._left_aids_paned.panes())
        checklist_id = str(self._checklist_frame)
        warmup = self._is_warmup_case(self.current_case)
        if warmup and checklist_id in panes:
            self._left_aids_paned.forget(self._checklist_frame)
        elif not warmup and checklist_id not in panes:
            self._left_aids_paned.insert(0, self._checklist_frame, weight=0)
        if hasattr(self, "_session_paned") and hasattr(self, "_aids_paned"):
            aids_weight = 0 if warmup and not self._phrase_visible.get() else 1
            self._session_paned.pane(self._aids_paned, weight=aids_weight)

    def _update_case_info(self) -> None:
        if not hasattr(self, "_case_info_var"):
            return
        case = self.current_case or {}
        if self._is_warmup_case(case):
            self._case_info_var.set(t(
                "enc.warmup_info", "Beginner  •  No score  •  About 2 minutes"
            ))
            return
        parts = []
        diff = case.get("difficulty")
        if diff:
            badge = {"beginner": "🟢 Beginner", "intermediate": "🟡 Intermediate",
                     "advanced": "🔴 Advanced"}.get(diff, diff.capitalize())
            parts.append(badge)
        if case.get("coaching_mode"):
            parts.append("👨‍🏫 Coaching mode (untimed)")
        elif (mins := case.get("station_minutes")):
            parts.append(f"⏱ {mins} min station")
        obj = self._learning_objectives_text(case)
        if obj:
            parts.append(f"— {obj}")
        self._case_info_var.set("  ·  ".join(parts) if parts else "")

    @staticmethod
    def _learning_objectives_text(case: dict) -> str:
        """Normalize both current plural and legacy singular objective fields."""
        objectives = case.get("learning_objectives")
        if isinstance(objectives, (list, tuple)):
            values = [
                str(value).strip()
                for value in objectives
                if value is not None and str(value).strip()
            ]
            if values:
                return " • ".join(values)
        elif objectives:
            return str(objectives).strip()
        return str(
            case.get("learning_objective") or case.get("description") or ""
        ).strip()

    def _start_review(self) -> None:
        """Load a personalised 'Practice My Mistakes' session from past corrections."""
        from tkinter import messagebox
        from app.analysis import review_builder

        targets = review_builder.prepare_targets()
        if len(targets) < review_builder.MIN_TARGETS:
            messagebox.showinfo(
                "Practice My Mistakes",
                f"Not enough data yet — {len(targets)} / {review_builder.MIN_TARGETS} corrections collected.\n\n"
                "Finish a few more practice sessions and I'll build a personalised drill from your specific mistakes.",
            )
            return

        self.current_case = review_builder.build_review_case(targets)
        self.current_eval = review_builder.build_review_eval(targets)
        self.refresh_phrase_helper()
        self._refresh_aid_panels()
        self._append_system_message(
            f"Personalised review loaded with {len(targets)} target phrase(s) from your "
            "past sessions. The Phrase Helper shows them. Press ● Start when ready."
        )
        messagebox.showinfo(
            "Practice My Mistakes",
            f"Loaded {len(targets)} of your past corrections to practise out loud.\n\n"
            "The coach will set up situations where you produce the improved phrase.\n"
            "Press ● Start when you're ready.",
        )

    def reload_cases(self) -> None:
        """Reload and re-filter all cases after a native language change."""
        self._all_cases = _load_cases()
        self._system_labels = _system_display_labels()
        self._system_keys_by_label = {
            label: key for key, label in self._system_labels.items()
        }
        self._system_cb["values"] = [
            self._system_labels.get(key, key) for key in self._all_cases
        ]
        if self._system_cb["values"]:
            self._system_cb.current(0)
            self._on_system_change()

    def set_system(self, system_name: str) -> None:
        """Pre-select a system in the combo (called from dashboard recommendation)."""
        system_keys = list(self._all_cases)
        if system_name in self._system_keys_by_label:
            system_name = self._system_keys_by_label[system_name]
        if system_name in system_keys:
            self._system_cb.current(system_keys.index(system_name))
            self._on_system_change()
        elif system_keys:
            self._system_cb.current(0)
            self._on_system_change()

    def select_case(self, system_name: str, case_id: str | None = None) -> None:
        """Pre-select a system and, optionally, one exact case/drill id."""
        self.set_system(system_name)
        if not case_id or not hasattr(self, "_case_cb_cases"):
            return
        for idx, case in enumerate(self._case_cb_cases):
            if case.get("id") == case_id:
                self._case_cb.current(idx)
                self._on_case_change()
                return

    def load_presentation(self, case: dict, eval_data: Optional[dict]) -> None:
        """Load a deferred 'present this case to an attending' session built
        from a past encounter (launched from Session History)."""
        self.current_case = case
        self.current_eval = eval_data
        if hasattr(self, "_chart_var"):
            self._chart_var.set(_has_chart_material(case))
        self._sync_phase_bar_visibility()
        self.refresh_phrase_helper()
        self._refresh_aid_panels()
        self._append_system_message(
            f"Case presentation loaded: {case.get('patient_name', '')}. "
            "The attending will open the round and ask you to present. "
            "Press ● Start when ready."
        )

    # ── Clinical chart panel ─────────────────────────────────────────────────

    def _build_chart_panel(self) -> None:
        self._chart_frame = tk.Frame(self._right_aids_paned, bg="#f8fafc", relief=tk.FLAT, bd=0, highlightbackground="#e5e7eb", highlightthickness=1)
        header = tk.Frame(self._chart_frame, bg="#f8fafc")
        header.pack(fill=tk.X)
        tk.Label(header, text=t("encounter.chart_header", "🗂 Clinical Chart — visible before you speak"),
                 font=("Segoe UI", 9, "bold"), bg="#f8fafc", anchor="w").pack(
            side=tk.LEFT, padx=8, pady=2)

        self._chart_text = tk.Text(
            self._chart_frame, wrap=tk.WORD, height=7, font=("Segoe UI", 9),
            bg="#ffffff", relief=tk.FLAT, padx=8, pady=6, cursor="arrow",
        )
        sb = ttk.Scrollbar(self._chart_frame, command=self._chart_text.yview)
        self._chart_text.configure(yscrollcommand=sb.set)
        sb.pack(side=tk.RIGHT, fill=tk.Y)
        self._chart_text.pack(fill=tk.BOTH, expand=True, padx=8, pady=(0, 6))
        self._chart_text.tag_configure("title", font=("Segoe UI", 10, "bold"), foreground="#0f172a")
        self._chart_text.tag_configure("section", font=("Segoe UI", 9, "bold"), foreground="#2563eb", spacing1=7)
        self._chart_text.tag_configure("task", foreground="#7c2d12", lmargin1=12, lmargin2=12)
        self._chart_text.tag_configure("body", foreground="#111827", lmargin1=12, lmargin2=18)
        self._chart_text.tag_configure("abnormal", foreground="#b91c1c", lmargin1=12, lmargin2=18)
        self._chart_text.tag_configure("hint", font=("Segoe UI", 8, "italic"), foreground="#6b7280", spacing1=6)

    def _chart_patient_line(self, case: dict, chart: dict) -> str:
        patient = chart.get("patient") if isinstance(chart.get("patient"), dict) else {}
        name = patient.get("name") or case.get("patient_name") or "Unknown patient"
        age = patient.get("age") or case.get("age")
        sex = patient.get("sex") or patient.get("gender") or case.get("gender")
        location = patient.get("location") or chart.get("location")
        parts = [str(name)]
        if age:
            parts.append(f"{age} y")
        if sex:
            parts.append(str(sex))
        if location:
            parts.append(str(location))
        return " | ".join(parts)

    def _insert_chart_section(self, title: str, value) -> None:
        if not value:
            return
        txt = self._chart_text
        txt.insert(tk.END, f"{title}\n", "section")
        if isinstance(value, dict):
            for key, item in value.items():
                txt.insert(tk.END, f"- {key}: {item}\n", "body")
            return
        if isinstance(value, list):
            for item in value:
                tag = "body"
                if isinstance(item, dict):
                    label = item.get("label") or item.get("test") or item.get("name") or item.get("time") or "Item"
                    result = item.get("value") or item.get("result") or item.get("text") or ""
                    detail = []
                    if item.get("range"):
                        detail.append(f"range {item['range']}")
                    if item.get("flag"):
                        detail.append(str(item["flag"]))
                        if str(item["flag"]).lower() not in {"normal", "stable"}:
                            tag = "abnormal"
                    suffix = f" ({', '.join(detail)})" if detail else ""
                    txt.insert(tk.END, f"- {label}: {result}{suffix}\n", tag)
                else:
                    txt.insert(tk.END, f"- {item}\n", tag)
            return
        txt.insert(tk.END, f"{value}\n", "body")

    def _render_chart_panel(self) -> None:
        case = self.current_case or {}
        chart = case.get("clinical_chart") or {}
        task = case.get("chart_task") or {}
        txt = self._chart_text
        txt.config(state=tk.NORMAL)
        txt.delete("1.0", tk.END)

        title = task.get("title") or case.get("chief_complaint") or "Patient chart"
        txt.insert(tk.END, f"{title}\n", "title")
        if task.get("student_goal"):
            txt.insert(tk.END, f"Task: {task['student_goal']}\n", "task")
        elif task.get("audience"):
            txt.insert(tk.END, f"Audience: {task['audience']}\n", "task")

        txt.insert(tk.END, "Patient\n", "section")
        txt.insert(tk.END, f"- {self._chart_patient_line(case, chart)}\n", "body")
        complaint = chart.get("chief_complaint") or case.get("chief_complaint")
        if complaint:
            txt.insert(tk.END, f"- Chief complaint: {complaint}\n", "body")

        self._insert_chart_section("Triage / nurse note", chart.get("triage_note"))
        self._insert_chart_section("Vitals", chart.get("vitals"))
        self._insert_chart_section("Labs", chart.get("labs"))
        self._insert_chart_section("ECG / imaging", chart.get("studies") or chart.get("imaging"))
        self._insert_chart_section("Active orders / plan", chart.get("orders") or chart.get("plan"))
        self._insert_chart_section("Must say", task.get("must_say"))

        if not _has_chart_material(case):
            txt.insert(
                tk.END,
                "\nOnly basic registration information is visible here. Hidden history still needs to be elicited from the patient.\n",
                "hint",
            )
        txt.config(state=tk.DISABLED)

    # ── Guided-script panel ───────────────────────────────────────────────────

    def _build_guided_panel(self) -> None:
        self._gs_frame = tk.Frame(self._right_aids_paned, bg="#eff6ff", relief=tk.FLAT, bd=0, highlightbackground="#e5e7eb", highlightthickness=1)
        header = tk.Frame(self._gs_frame, bg="#eff6ff")
        header.pack(fill=tk.X)
        tk.Label(header, text=t("enc.gs_header", "🧭 Guided Script — read the ▶ line aloud, then listen"),
                 font=("Segoe UI", 9, "bold"), bg="#eff6ff", anchor="w").pack(
            side=tk.LEFT, padx=8, pady=2)
        ttk.Button(header, text=t("enc.gs_skip_btn", "Skip step ▸"), command=self._gs_skip).pack(
            side=tk.RIGHT, padx=8, pady=2)

        self._gs_text = tk.Text(
            self._gs_frame, wrap=tk.WORD, height=5, font=("Segoe UI", 10),
            bg="#ffffff", relief=tk.FLAT, padx=8, pady=6, cursor="arrow",
        )
        sb = ttk.Scrollbar(self._gs_frame, command=self._gs_text.yview)
        self._gs_text.configure(yscrollcommand=sb.set)
        sb.pack(side=tk.RIGHT, fill=tk.Y)
        self._gs_text.pack(fill=tk.BOTH, expand=True, padx=8, pady=(0, 6))
        self._gs_text.tag_configure("done", foreground="#9ca3af", lmargin1=8, lmargin2=24, overstrike=True)
        self._gs_text.tag_configure("current", font=("Segoe UI", 11, "bold"), foreground="#1d4ed8",
                                    lmargin1=8, lmargin2=24, spacing1=4, spacing3=4)
        self._gs_text.tag_configure("pending", foreground="#374151", lmargin1=8, lmargin2=24)
        self._gs_text.tag_configure("label", font=("Segoe UI", 8), foreground="#6b7280", lmargin1=24)

    def _gs_skip(self) -> None:
        if self._gs_index < len(self._gs_steps):
            self._gs_index += 1
            self._render_guided()

    def _render_guided(self) -> None:
        txt = self._gs_text
        txt.config(state=tk.NORMAL)
        txt.delete("1.0", tk.END)
        for i, step in enumerate(self._gs_steps):
            if i < self._gs_index:
                txt.insert(tk.END, f"✔ {step['question']}\n", "done")
            elif i == self._gs_index:
                txt.insert(tk.END, f"▶ {step['question']}\n", "current")
                txt.insert(tk.END, f"   ({step['label']})\n", "label")
            else:
                txt.insert(tk.END, f"· {step['question']}\n", "pending")
        if self._gs_index >= len(self._gs_steps):
            txt.insert(tk.END, "\n🎉 Script finished — summarize and close the consultation.\n", "current")
        else:
            # Keep the active step in view.
            txt.see(f"{self._gs_index + 1}.0")
        txt.config(state=tk.DISABLED)

    # ── Showing/hiding the scaffold panels ────────────────────────────────────

    def _aids_supported(self) -> bool:
        return supports_history_coverage(self.current_case)

    def _refresh_aid_panels(self) -> None:
        if not hasattr(self, "_chart_frame"):
            return
        supported = self._aids_supported()
        show_chart = bool(self._chart_var.get())
        show_gs = self._guided_var.get() and supported

        if show_chart:
            self._render_chart_panel()
        if show_gs:
            self._gs_steps = build_guided_script(self.current_case or {})
            self._gs_index = 0
            self._render_guided()

        # Sync chart/GS panes within the right column. The Open Book sheet
        # (UI-02, OpenBookSessionMixin) manages its own pane membership in
        # `_right_aids_paned` independently — it opens/closes via its own
        # control-row chip rather than this checkbox row.
        right = self._right_aids_paned
        current_right = set(right.panes())
        chart_path = str(self._chart_frame)
        gs_path = str(self._gs_frame)
        chart_shown = chart_path in current_right
        gs_shown = gs_path in current_right

        if chart_shown != show_chart or gs_shown != show_gs:
            if chart_shown:
                right.forget(self._chart_frame)
            if gs_shown:
                right.forget(self._gs_frame)
            if show_chart:
                right.add(self._chart_frame, weight=1)
            if show_gs:
                right.add(self._gs_frame, weight=1)

        # Show/hide the right column in the horizontal aids split. Checking
        # `right.panes()` (rather than just show_chart/show_gs) after the
        # add/forget above also keeps the column visible while only the Open
        # Book sheet occupies it.
        need_right = show_chart or show_gs or bool(right.panes())
        right_path = str(right)
        right_in_aids = right_path in set(self._aids_paned.panes())

        if need_right and not right_in_aids:
            self._aids_paned.add(right, weight=1)
        elif not need_right and right_in_aids:
            self._aids_paned.forget(right)

        self._refresh_presentation_soap_button()

        if self._guided_var.get() and not supported:
            from tkinter import messagebox
            messagebox.showinfo(
                "Practice aids",
                "Guided script works with standard patient cases.\n"
                "Skill drills and personalised reviews bring their own scaffolding "
                "(see the Phrase Helper).",
            )
            self._guided_var.set(False)

    # ── Session hooks ─────────────────────────────────────────────────────────

    def _add_extra_controls(self, ctrl_frame: tk.Frame) -> None:
        self._help_continue_btn = tk.Button(
            ctrl_frame,
            text=t("enc.help_continue_btn", "💡 Help me continue"),
            font=("Segoe UI", 9, "bold"),
            bg="#fef08a",
            fg="#854d0e",
            relief=tk.FLAT,
            activebackground="#fde047",
            cursor="hand2",
            command=self._on_help_continue,
            state=tk.DISABLED,
        )
        self._presentation_soap_btn = ttk.Button(
            ctrl_frame, text=t("presentation_soap.entry_btn", "📄 SOAP"),
            command=self._open_presentation_soap_sheet,
        )
        # Conditionally rendered (§UI-11 진입점): stays unpacked until a
        # presentation case with a carried-forward SOAP note is loaded — an
        # entry point to an empty sheet is never built, not just disabled.
        self._help_continue_btn.pack(side=tk.RIGHT, padx=6, pady=6)
        # UI-02: Open Book sits beside "Help me continue" — they answer the
        # two different reasons a learner stalls. "Help me continue" is for
        # not knowing how to phrase the next question; Open Book is for not
        # knowing what the next question *is* (§액션).
        self._add_open_book_chip(ctrl_frame)

    def _on_help_continue(self) -> None:
        """Give one context-first continuation cue — deterministic, no LLM."""
        if not self._running or not self._aids_supported():
            return
        domain = self._tracker.next_hint()
        if domain is None:
            self._append_system_message(
                "💡 You have enough key information. Summarize what you heard, "
                "check that you understood correctly, and close the consultation."
            )
            reason = "wrap_up"
            key = "summary_closing"
            phase = 4
        else:
            reason = domain.get("_hint_reason", "continue")
            key = domain.get("key", "")
            phase = domain.get("_hint_phase", 0)
            label = domain.get("label", "Next question")
            question = (domain.get("questions") or [""])[0]
            lead = {
                "follow_up": "Follow up on what the patient just said.",
                "catch_up": "Check an important area that may have been missed.",
            }.get(reason, "Keep the interview moving.")
            self._append_system_message(
                f"💡 {lead}\n🎯 Focus: {label}\nTry: “{question}”"
            )

        turns = getattr(self, "_transcript", []) or []
        last_turn = turns[-1].get("turn_index") if turns else None
        self._record_learning_event(
            "help_continue",
            domain=key,
            phase=phase,
            reason=reason,
            after_turn_index=last_turn,
        )
        aids = (self.current_case or {}).get("practice_aids")
        if isinstance(aids, dict):
            aids["hints_used"] = aids.get("hints_used", 0) + 1

    def _report_current_case(self) -> None:
        case = self.current_case or {}
        content_id = str(case.get("id") or "")
        if not content_id:
            return
        from app.ui.report_dialogs import show_content_issue_report_dialog
        show_content_issue_report_dialog(
            self.frame, content_type="patient_case", content_id=content_id,
            content_title=str(case.get("patient_name") or content_id),
            surface="practice_case_list",
        )

    def _refresh_presentation_soap_button(self) -> None:
        """Show/hide the "SOAP" control-row button (§UI-11 진입점) — appears
        only for a presentation case that carried forward an AI or student
        SOAP note, never merely disabled."""
        if not hasattr(self, "_presentation_soap_btn"):
            return
        show = ((self.current_case or {}).get("system") == "presentation"
                and has_presentation_soap(self.current_case))
        packed = self._presentation_soap_btn.winfo_manager() == "pack"
        if show and not packed:
            self._presentation_soap_btn.pack(side=tk.RIGHT, padx=6, pady=6)
        elif not show and packed:
            self._presentation_soap_btn.pack_forget()

    def _open_presentation_soap_sheet(self) -> None:
        # Never modal (§데스크톱 구현 메모) — a live presentation's microphone
        # must stay usable while this is open.
        show_presentation_soap_sheet(self.frame, self.current_case or {})

    def _on_user_turn(self, text: str) -> None:
        if not self._running or not self._aids_supported():
            return
        newly = self._tracker.update(text)
        self._refresh_live_checklist()
        self.refresh_open_book_usage()
        if not newly:
            return
        if self._guided_var.get() and self._gs_index < len(self._gs_steps):
            # Auto-advance past every consecutive step the student has now covered.
            while (self._gs_index < len(self._gs_steps)
                   and self._gs_steps[self._gs_index]["domain"] in self._tracker.resolved):
                self._gs_index += 1
            self._render_guided()

    def _on_patient_turn(self, text: str) -> None:
        """Bias help toward a follow-up and corroborate garbled learner ASR."""
        if not self._running or not self._aids_supported():
            return
        newly = self._tracker.note_patient_turn(text)
        self._refresh_live_checklist()
        self.refresh_open_book_usage()
        if not newly:
            return
        if self._guided_var.get() and self._gs_index < len(self._gs_steps):
            while (self._gs_index < len(self._gs_steps)
                   and self._gs_steps[self._gs_index]["domain"] in self._tracker.resolved):
                self._gs_index += 1
            self._render_guided()

    # ── UI-18: Live Checklist Card ──────────────────────────────────────────

    def _after_opening_scaffold_resolved(self) -> None:
        """Build the checklist once per session, after the Opening Scaffold
        card (if any) has had its slot — see SessionBase._on_start."""
        self._setup_open_book()
        objectives = (self.current_case or {}).get("learning_objectives") or []
        if not objectives or not self._aids_supported():
            self._objective_rules = []
            return
        case_json = json.dumps(self.current_case or {})
        self._objective_rules = coverage_engine.rules_for(case_json, objectives)
        if self._checklist_card is None:
            self._checklist_card = LiveChecklistCard(
                self._transcript_container, on_row_tap=self._on_checklist_row_tap)
        self._checklist_card.pack(fill=tk.X, before=self._transcript_text, pady=(0, 4))
        self._refresh_live_checklist()

    def _refresh_live_checklist(self) -> None:
        if self._checklist_card is None or not self._objective_rules:
            return
        objectives = [rule.objective for rule in self._objective_rules]
        evidence = coverage_engine.evaluate(
            self._objective_rules, self._tracker, self._transcript)
        rows = coverage_engine.checklist_rows(objectives, evidence)
        self._checklist_card.set_rows(rows)

    def _on_checklist_row_tap(self, objective: str) -> None:
        """A learner correction — only propagates for single-domain rules
        (ObjectiveRule.propagates_manual_tick); a multi-domain or token-only
        row has no single tracker key an honest tap could flip."""
        rule = next((r for r in self._objective_rules if r.objective == objective), None)
        if rule is None or not rule.propagates_manual_tick:
            return
        domain = rule.domains[0]
        current = domain in self._tracker.resolved
        self._tracker.set_manual_override(domain, not current)
        self._refresh_live_checklist()

    def _on_stop(self, discard: bool = False) -> None:
        super()._on_stop(discard=discard)
        if hasattr(self, "_help_continue_btn"):
            self._help_continue_btn.config(state=tk.DISABLED)
        if self._checklist_card is not None:
            try:
                self._checklist_card.destroy()
            except Exception:
                pass
            self._checklist_card = None
        self._objective_rules = []
        self._on_stop_open_book()

    def _build_system_prompt(self) -> str:
        # Roll the per-session complexity modifier on a copy of the case so the
        # cached case list is never mutated and the session row records exactly
        # what the live patient was instructed to act out.
        # Pass the user's explicit behaviour choice; defaults to "random" for
        # clinical tracks, irrelevant for drills/foundations (skipped internally).
        chosen_behavior = BEHAVIOR_OPTIONS.get(self._behavior_var.get(), "random")
        self.current_case = assign_complexity_modifier(self.current_case, forced_behavior=chosen_behavior)

        # Patient register dial — recorded on the (copied) case so the prompt
        # builder applies it and the analysis sees what the patient was told.
        self.current_case["patient_register"] = REGISTER_OPTIONS.get(
            self._register_var.get(), "clinical"
        )
        self.current_case["standard_patient_affect"] = AFFECT_OPTIONS.get(
            self._affect_var.get(), "neutral"
        )
        self.current_case["standard_patient_personality"] = PERSONALITY_OPTIONS.get(
            self._personality_var.get(), "typical"
        )
        accent = self._accent_labels.get(self._accent_var.get(), "us")
        if accent == "random":
            accent = random.choice(list(LISTENING_ACCENTS.keys()))
        style = self._style_labels.get(self._style_var.get(), "clear")
        self._pace_override = self._pace_labels.get(self._pace_var.get())
        self.current_case["listening_accent"] = accent
        self.current_case["speech_style"] = style
        self.current_case["ai_speaking_pace"] = (
            self._pace_override
            or queries.get_setting("ai_speaking_pace", "normal")
        )
        self.current_case["vary_voice"] = bool(self._vary_voice_var.get())

        guided = self._guided_var.get() and self._aids_supported()
        if guided:
            # Guided script is a beginner scaffold: no surprise behavioral
            # twist, patient slows down (coaching mode). Open Book (UI-02)
            # makes no such change — unlike v1, it is a rescue aid available
            # whenever a case has a diagnosis to reveal, not a mode switch,
            # matching Android (OpenBookEngine never touches
            # complexity/coaching_mode; see docs/parity/specs/UI-02.md).
            self.current_case.pop("active_complexity_modifier", None)
            self.current_case["coaching_mode"] = True
            self.current_case["practice_aids"] = {
                "guided_script": True,
                "hints_used": 0,
            }

        # Fresh per-session scaffold state.
        self._tracker.reset(self.current_case)
        self._refresh_aid_panels()
        if self._aids_supported() and hasattr(self, "_help_continue_btn"):
            self._help_continue_btn.config(state=tk.NORMAL)

        lang_name = config.native_language_name(_native_language_code())
        prompt = build_patient_prompt(self.current_case, native_language=lang_name)
        listening_instructions = [
            listening_accent_instruction(accent),
            speech_clarity_instruction(style),
        ]
        additions = [item for item in listening_instructions if item]
        if additions:
            prompt += "\n\nPATIENT LISTENING PROFILE:\n" + "\n".join(additions)
        return prompt

    def _extra_voice_config(self) -> dict:
        if not self._vary_voice_var.get() or self.dev_mode:
            return {}
        backend = queries.get_setting("voice_backend", "gemini")
        voices = BACKEND_VOICES.get(backend)
        if not voices:
            return {}
        return {"voice_name": random.choice(voices)}
