"""
Survival English tab — random real-life conversation practice + listening
challenge dials.

Two learner pains drive this tab (both from living abroad, not from exams):

1. SPEAKING: real life throws completely random moments at you — "what beer do
   you want?", "did you catch what that announcement said?", a neighbor at the
   mailboxes — and none of them follow a script. The tab drops the learner into
   a random everyday situation where the AI speaks FIRST, so they must react
   like in real life. Surprise mode hides the situation entirely until the AI
   starts talking.

2. LISTENING: real people don't speak like studio-clear AI voices. The dials
   here vary the accent (British/Australian/Indian/Filipino/…), the delivery
   (natural connected speech → fast mumbly "hard mode"), and the speaking pace.
   The shared 🔊 AI speed slider (bottom bar) adds an explicit provider-aware
   speed plan: OpenAI's documented control plus any local residual, or a
   complete-turn local stretch for Gemini Live.
"""
import hashlib
import json
import random
import tkinter as tk
from app.ui import theme
from tkinter import ttk

import config
from app.i18n import t
from app.db import queries
from app.ui.session_base import SessionBase
from app.ui.phrasebook_session_mixin import PhrasebookSessionMixin
from app.analysis.prompt_builder import (
    LISTENING_ACCENTS, SPEECH_CLARITY_STYLES, build_survival_advanced_beta_prompt,
    build_survival_prompt,
)
from app.analysis import scene_transition_catalog
from app.voice.scene_transition import NARRATOR_ROLE, supports_scene_transitions
from app.analysis.survival_composer import (
    choose_novel_situation,
    compose_novel_survival_situation,
    estimate_survival_variant_counts,
    public_brief_for,
    survival_variant_key,
    surprise_reveal_for,
)

RAPID_FIRE_ID = "survival_rapid_fire"
RAPID_FIRE_SAMPLE_SIZE = 12

# Voices known-valid per live backend, used when "vary the AI voice" is on so
# the learner's ear doesn't overfit to a single speaker.
BACKEND_VOICES = {
    "gemini": ["Puck", "Charon", "Kore", "Fenrir", "Aoede"],
    "openai": ["marin", "cedar", "alloy", "ash", "ballad", "coral", "echo", "sage", "shimmer", "verse"],
}


class SurvivalTab(PhrasebookSessionMixin, SessionBase):
    def __init__(self, parent: ttk.Notebook, dev_mode: bool = False):
        self.frame = tk.Frame(parent, bg=theme.PALETTE["bg"])
        super().__init__(self.frame, dev_mode=dev_mode)
        self.mode = "survival"
        self._situations: list[dict] = []
        self._personas: list[dict] = []
        self._roles: list[dict] = []
        self._goals: list[dict] = []
        self._twists: list[dict] = []
        self._user_states: list[dict] = []
        self._rapid_fire_pool: list[str] = []
        self._last_hidden_ai_turn: tuple[int, str] | None = None
        self._load_situations()
        self._build_ui()
        self._on_selection_change()

    # ── Data ──────────────────────────────────────────────────────────────────

    def _load_json_list(self, path: str, key: str) -> list[dict]:
        try:
            with open(path, encoding="utf-8") as f:
                data = json.load(f)
            return data.get(key, [])
        except Exception:
            return []

    def _load_situations(self) -> None:
        try:
            with open(config.SURVIVAL_SITUATIONS_PATH, encoding="utf-8") as f:
                data = json.load(f)
            self._situations = data.get("situations", [])
            self._rapid_fire_pool = data.get("rapid_fire_questions", [])
            self._personas = self._load_json_list(config.SURVIVAL_PERSONAS_PATH, "personas")
            self._roles = self._load_json_list(config.SURVIVAL_ROLES_PATH, "roles")
            self._goals = self._load_json_list(config.SURVIVAL_GOALS_PATH, "goals")
            self._twists = self._load_json_list(config.SURVIVAL_TWISTS_PATH, "twists")
            self._user_states = self._load_json_list(config.SURVIVAL_USER_STATES_PATH, "user_states")
        except Exception:
            self._situations = []
            self._personas = []
            self._roles = []
            self._goals = []
            self._twists = []
            self._user_states = []
            self._rapid_fire_pool = []

    def _load_eval(self) -> dict | None:
        import os
        path = os.path.join(config.EVAL_DIR, "survival.json")
        try:
            with open(path, encoding="utf-8") as f:
                return json.load(f)
        except Exception:
            return None

    def _categories(self) -> list[str]:
        seen: list[str] = []
        for s in self._situations:
            cat = s.get("category", "Other")
            if cat not in seen:
                seen.append(cat)
        return seen

    def _rapid_fire_label(self) -> str:
        return t("survival.rapid_fire", "⚡ Reaction Sprint (lived questions)")

    def _visible_situations(self) -> list[dict]:
        cat = self._category_var.get()
        if cat == t("survival.all_categories", "All categories"):
            return self._situations
        return [s for s in self._situations if s.get("category") == cat]

    def _variant_counts(self) -> dict:
        return estimate_survival_variant_counts(
            self._situations,
            personas=self._personas,
            roles=self._roles,
            goals=self._goals,
            twists=self._twists,
            user_states=self._user_states,
            accent_count=len(LISTENING_ACCENTS),
            style_count=len(SPEECH_CLARITY_STYLES),
        )

    def _completed_variant_count(self) -> int:
        seen: set[str] = set()
        try:
            for case in queries.list_survival_practice_cases(limit=5000):
                if case.get("scenario_type") == "rapid_fire":
                    continue
                key = survival_variant_key(case)
                if key.strip("|"):
                    seen.add(key)
        except Exception:
            return 0
        return len(seen)

    def _practice_history(self) -> tuple[dict[str, int], set[str]]:
        """Return per-frame counts and exact composed variants already used."""
        counts: dict[str, int] = {}
        seen: set[str] = set()
        try:
            cases = queries.list_survival_practice_cases(limit=5000)
        except Exception:
            return counts, seen
        for case in cases:
            if case.get("scenario_type") == "rapid_fire":
                continue
            case_id = str(case.get("id") or "")
            if case_id:
                counts[case_id] = counts.get(case_id, 0) + 1
            key = survival_variant_key(case)
            if key.strip("|"):
                seen.add(key)
        return counts, seen

    def _adaptive_focus_tags(self) -> set[str]:
        """Map the weakest measured listening skill back to scenario tags."""
        try:
            from app.db.listening_queries import list_listening_attempts
            from app.analysis.listening_drill import progress_summary
            weakest = progress_summary(list_listening_attempts()).get("weakest_tag")
        except Exception:
            weakest = None
        aliases = {
            "letters_numbers": {"numbers", "announcement"},
            "phone_digits": {"numbers", "phone_call"},
            "times": {"schedule", "numbers"},
            "time_windows": {"schedule", "numbers"},
            "prices": {"price", "money", "ordering"},
            "directions": {"directions", "travel"},
            "names": {"social", "peer"},
            "indirect_request": {"boundary", "social"},
            "alternatives": {"options", "preference"},
            "connected_speech": {"social", "peer", "ordering"},
            "contrast_correction": {"misunderstanding", "numbers", "time"},
            "dates": {"schedule", "time"},
            "food_choices": {"food", "ordering", "options"},
            "indirect_information": {"social", "boundary"},
            "locations": {"directions", "travel"},
            "place_names": {"directions", "travel"},
            "places": {"directions", "travel"},
            "quantities": {"numbers", "ordering"},
            "reductions": {"social", "peer", "ordering"},
            "relationship_mapping": {"social", "group"},
            "sequence": {"directions", "schedule"},
            "years": {"schedule", "time"},
        }
        return aliases.get(str(weakest), {str(weakest)} if weakest else set())

    def _stats_text(self) -> str:
        counts = self._variant_counts()
        return t(
            "survival.variant_stats",
            "{scene:,} scene variants · {listening:,} listening variants · tried {done:,}",
            scene=counts.get("scene_variants", 0),
            listening=counts.get("listening_variants", 0),
            done=self._completed_variant_count(),
        )

    # ── UI ────────────────────────────────────────────────────────────────────

    def _build_ui(self) -> None:
        header = tk.Frame(self.frame, bg="#f3f4f6", relief=tk.FLAT, bd=0, highlightbackground="#e5e7eb", highlightthickness=1)
        header.pack(fill=tk.X, padx=6, pady=4)

        tk.Label(
            header,
            text=(
                t("survival.tagline",
                  "Real life doesn't follow a script. A random everyday situation — the AI talks first, you react.")
                + "\n" + self._stats_text()
            ),
            bg="#f3f4f6", font=("Segoe UI", 9, "italic"), foreground="#6b7280",
            anchor="w",
        ).grid(row=0, column=0, columnspan=6, padx=8, pady=(6, 2), sticky="w")

        # Row 1: situation picker
        tk.Label(header, text=t("survival.situation_label", "Situation:"),
                 bg="#f3f4f6", font=("Segoe UI", 10)).grid(row=1, column=0, padx=(8, 2), pady=4, sticky="w")

        self._category_var = tk.StringVar(value=t("survival.all_categories", "All categories"))
        self._category_cb = ttk.Combobox(
            header, textvariable=self._category_var, state="readonly", width=18,
            values=[t("survival.all_categories", "All categories")] + self._categories(),
        )
        self._category_cb.grid(row=1, column=1, padx=2, pady=4, sticky="w")
        self._category_cb.bind("<<ComboboxSelected>>", self._on_category_change)

        self._situation_var = tk.StringVar()
        self._situation_cb = ttk.Combobox(
            header, textvariable=self._situation_var, state="readonly", width=38,
        )
        self._situation_cb.grid(row=1, column=2, padx=2, pady=4, sticky="w")
        self._situation_cb.bind("<<ComboboxSelected>>", self._on_selection_change)

        self._random_btn = ttk.Button(
            header, text=t("survival.random_btn", "🎲 Random"),
            command=self._pick_random,
        )
        self._random_btn.grid(row=1, column=3, padx=4, pady=4, sticky="w")

        self._surprise_var = tk.BooleanVar(value=False)
        self._surprise_cb = tk.Checkbutton(
            header, text=t("survival.surprise_mode", "🙈 Surprise me (don't tell me the situation)"),
            variable=self._surprise_var, command=self._on_surprise_toggle,
            bg="#f3f4f6", font=("Segoe UI", 9), anchor="w",
        )
        self._surprise_cb.grid(row=1, column=4, padx=6, pady=4, sticky="w")

        # Row 2: situation description
        self._desc_var = tk.StringVar(value="")
        self._desc_label = tk.Label(
            header, textvariable=self._desc_var, bg="#f3f4f6",
            font=("Segoe UI", 9), foreground="#374151", anchor="w",
            wraplength=760, justify=tk.LEFT,
        )
        self._desc_label.grid(row=2, column=0, columnspan=6, padx=8, pady=(0, 4), sticky="w")

        # Row 3: listening challenge dials
        dials = tk.Frame(header, bg="#eef2ff", relief=tk.FLAT, bd=0, highlightbackground="#e5e7eb", highlightthickness=1)
        dials.grid(row=3, column=0, columnspan=6, padx=6, pady=(2, 6), sticky="ew")
        header.columnconfigure(4, weight=1)

        challenge_row = tk.Frame(dials, bg="#eef2ff")
        challenge_row.pack(fill=tk.X)

        tk.Label(challenge_row, text=t("survival.listening_label", "🎧 Listening challenge:"),
                 bg="#eef2ff", font=("Segoe UI", 9, "bold"), foreground="#3730a3").pack(
            side=tk.LEFT, padx=(8, 6), pady=4)

        # Accent
        tk.Label(challenge_row, text=t("survival.accent_label", "Accent"),
                 bg="#eef2ff", font=("Segoe UI", 9)).pack(side=tk.LEFT, padx=(4, 2))
        self._accent_random_label = t("survival.accent_random", "🎲 Random")
        self._accent_labels = {self._accent_random_label: "random"}
        for key, (name, _) in LISTENING_ACCENTS.items():
            self._accent_labels[name] = key
        self._accent_var = tk.StringVar(value=self._accent_random_label)
        self._accent_cb = ttk.Combobox(
            challenge_row, textvariable=self._accent_var, state="readonly", width=16,
            values=list(self._accent_labels.keys()),
        )
        self._accent_cb.pack(side=tk.LEFT, padx=(0, 8), pady=4)

        # Delivery / clarity
        tk.Label(challenge_row, text=t("survival.style_label", "Delivery"),
                 bg="#eef2ff", font=("Segoe UI", 9)).pack(side=tk.LEFT, padx=(4, 2))
        self._style_labels = {}
        for key, (name, _) in SPEECH_CLARITY_STYLES.items():
            self._style_labels[name] = key
        default_style_label = SPEECH_CLARITY_STYLES["natural"][0]
        self._style_var = tk.StringVar(value=default_style_label)
        self._style_cb = ttk.Combobox(
            challenge_row, textvariable=self._style_var, state="readonly", width=22,
            values=list(self._style_labels.keys()),
        )
        self._style_cb.pack(side=tk.LEFT, padx=(0, 8), pady=4)

        # Pace (prompt-level; the 🔊 AI speed slider below is the guaranteed dial)
        tk.Label(challenge_row, text=t("survival.pace_label", "Pace"),
                 bg="#eef2ff", font=("Segoe UI", 9)).pack(side=tk.LEFT, padx=(4, 2))
        self._pace_labels = {
            t("survival.pace_default", "App default"): None,
            t("survival.pace_slow", "Slow"): "slow",
            t("survival.pace_normal", "Normal"): "normal",
            t("survival.pace_fast", "Fast"): "fast",
            t("survival.pace_challenge", "Challenge (busy native)"): "challenge",
        }
        self._pace_var = tk.StringVar(value=t("survival.pace_default", "App default"))
        self._pace_cb = ttk.Combobox(
            challenge_row, textvariable=self._pace_var, state="readonly", width=20,
            values=list(self._pace_labels.keys()),
        )
        self._pace_cb.pack(side=tk.LEFT, padx=(0, 8), pady=4)

        self._vary_voice_var = tk.BooleanVar(value=True)

        # Session area (shared transcript/controls, incl. the 🔊 AI speed slider)
        session_container = tk.Frame(self.frame)
        session_container.pack(fill=tk.BOTH, expand=True)
        self._build_session_ui(session_container)
        self._build_listening_tools(dials)

        self._refresh_situation_list()

    def _build_listening_tools(self, parent: tk.Frame) -> None:
        """Build controls that make this a real ear-training mode, not subtitles."""
        row = tk.Frame(parent, bg="#eef2ff")
        row.pack(fill=tk.X, padx=6, pady=(0, 5))

        self._ear_only_var = tk.BooleanVar(
            value=queries.get_setting("survival_ear_only", "true") == "true"
        )
        self._ear_only_cb = tk.Checkbutton(
            row,
            text=t("survival.ear_only", "🙉 Ear-only: hide AI words"),
            variable=self._ear_only_var,
            command=self._on_ear_only_toggle,
            bg="#eef2ff",
            font=("Segoe UI", 9, "bold"),
        )
        self._ear_only_cb.pack(side=tk.LEFT, padx=(2, 4))
        self._reveal_last_btn = ttk.Button(
            row,
            text=t("survival.reveal_last", "👁 Reveal last line"),
            command=self._reveal_last_line,
            state=tk.DISABLED,
        )
        self._reveal_last_btn.pack(side=tk.LEFT, padx=(0, 12))

        tk.Label(
            row, text=t("survival.guaranteed_speed", "Guaranteed audio speed"),
            bg="#eef2ff", font=("Segoe UI", 9),
        ).pack(side=tk.LEFT, padx=(0, 3))
        ttk.Scale(
            row, from_=0.5, to=2.5, orient=tk.HORIZONTAL,
            variable=self._speed_var, length=170,
            command=self._on_playback_speed_change,
        ).pack(side=tk.LEFT, padx=(0, 3))
        self._survival_speed_value_label = tk.Label(
            row, text=f"{self._current_playback_speed():.2f}×", bg="#eef2ff",
            font=("Segoe UI", 9, "bold"), foreground="#3730a3", width=7,
        )
        self._survival_speed_value_label.pack(side=tk.LEFT, padx=(0, 10))
        self._speed_value_labels.append(self._survival_speed_value_label)

        self._vary_voice_cb = tk.Checkbutton(
            row, text=t("survival.vary_voice", "Vary AI voice"),
            variable=self._vary_voice_var, bg="#eef2ff", font=("Segoe UI", 9),
        )
        self._vary_voice_cb.pack(side=tk.LEFT, padx=4)

        self._listening_status_var = tk.StringVar(value=t(
            "survival.accent_note",
            "Speed is exact; accent and mumbling depend on the voice provider.",
        ))
        tk.Label(
            parent, textvariable=self._listening_status_var, bg="#eef2ff",
            font=("Segoe UI", 8, "italic"), foreground="#6b7280",
            anchor="w", justify=tk.LEFT, wraplength=850,
        ).pack(fill=tk.X, padx=10, pady=(0, 4))

    # ── Selection handling ────────────────────────────────────────────────────

    def _refresh_situation_list(self) -> None:
        names = [self._rapid_fire_label()] + [s.get("title", s.get("id", "?")) for s in self._visible_situations()]
        self._situation_cb.config(values=names)
        if self._situation_var.get() not in names:
            self._situation_var.set(names[0] if names else "")
        self._on_selection_change()

    def _on_category_change(self, event=None) -> None:
        self._refresh_situation_list()

    def _pick_random(self) -> None:
        pool = self._visible_situations()
        if not pool:
            return
        current = self._find_situation(self._situation_var.get()) or {}
        practice_counts, _ = self._practice_history()
        choice = choose_novel_situation(
            pool,
            practice_counts=practice_counts,
            exclude_ids={str(current.get("id") or "")},
            preferred_tags=self._adaptive_focus_tags(),
        )
        self._situation_var.set(choice.get("title", ""))
        self._on_selection_change()

    def _find_situation(self, title: str) -> dict | None:
        for s in self._situations:
            if s.get("title") == title:
                return s
        return None

    def _on_surprise_toggle(self) -> None:
        surprise = self._surprise_var.get()
        state = tk.DISABLED if surprise else "readonly"
        self._situation_cb.config(state=state)
        self._on_selection_change()

    def _on_ear_only_toggle(self) -> None:
        enabled = self._ear_only_var.get()
        queries.set_setting("survival_ear_only", "true" if enabled else "false")
        if hasattr(self, "_listening_status_var"):
            self._listening_status_var.set(t(
                "survival.ear_only_on" if enabled else "survival.ear_only_off",
                "AI words are hidden. Listen first; reveal only when needed."
                if enabled else "AI words are visible in the transcript.",
            ))

    def _reveal_last_line(self) -> None:
        if not getattr(self, "_running", False) or not self._last_hidden_ai_turn:
            self._listening_status_var.set(t(
                "survival.nothing_to_reveal", "No hidden AI line yet.",
            ))
            return
        turn_index, text = self._last_hidden_ai_turn
        self._record_learning_event(
            "transcript_reveal",
            turn_index=turn_index,
            source="survival_ear_only_last_line",
        )
        self._append_system_message(t(
            "survival.revealed_line", "👁 AI line [{turn}]: {text}",
            turn=turn_index, text=text,
        ))
        self._listening_status_var.set(t(
            "survival.reveal_tip",
            "Line revealed. Try repeating it aloud, then answer without rereading.",
        ))
        self._last_hidden_ai_turn = None
        if hasattr(self, "_reveal_last_btn"):
            self._reveal_last_btn.config(state=tk.DISABLED)

    def _on_selection_change(self, event=None) -> None:
        # Guard: called once before the session UI exists during __init__.
        if not hasattr(self, "_situation_cb"):
            return
        self.current_eval = self._load_eval()
        if self._surprise_var.get():
            self._desc_var.set(t(
                "survival.surprise_desc",
                "🙈 Surprise mode — a random situation will start when the AI speaks. Just react, like in real life."))
            self.current_case = {"id": "survival_surprise", "survival_mode": True}
            self.refresh_phrasebook_preview()
            return

        title = self._situation_var.get()
        if title == self._rapid_fire_label():
            self._desc_var.set(t(
                "survival.rapid_fire_desc",
                "⚡ The AI asks brisk, specific questions about today, the shared setting, and immediate everyday choices."))
            self.current_case = {
                "id": RAPID_FIRE_ID,
                "patient_name": self._rapid_fire_label().lstrip("⚡ ").strip(),
                "survival_mode": True,
                "scenario_type": "rapid_fire",
            }
            self.refresh_phrasebook_preview()
            return

        situation = self._find_situation(title)
        if not situation:
            self.current_case = None
            self._desc_var.set("")
            self.refresh_phrasebook_preview()
            return
        self._desc_var.set("📍 " + public_brief_for(situation))
        self.current_case = {
            "id": situation.get("id"),
            "patient_name": situation.get("title"),
            "survival_mode": True,
            "scenario_type": "situation",
        }
        self.refresh_phrasebook_preview()

    # ── Session hooks ─────────────────────────────────────────────────────────

    def _on_session_running_changed(self, running: bool) -> None:
        """Lock every prompt/scenario dial while preserving live speed tools."""
        if not hasattr(self, "_situation_cb"):
            return
        if running:
            self._category_cb.config(state=tk.DISABLED)
            self._situation_cb.config(state=tk.DISABLED)
            self._random_btn.config(state=tk.DISABLED)
            self._surprise_cb.config(state=tk.DISABLED)
            self._accent_cb.config(state=tk.DISABLED)
            self._style_cb.config(state=tk.DISABLED)
            self._pace_cb.config(state=tk.DISABLED)
            self._vary_voice_cb.config(state=tk.DISABLED)
            self._ear_only_cb.config(state=tk.DISABLED)
            if hasattr(self, "_reveal_last_btn"):
                self._reveal_last_btn.config(state=tk.DISABLED)
            return

        self._category_cb.config(state="readonly")
        self._situation_cb.config(
            state=tk.DISABLED if self._surprise_var.get() else "readonly"
        )
        self._random_btn.config(state=tk.NORMAL)
        self._surprise_cb.config(state=tk.NORMAL)
        self._accent_cb.config(state="readonly")
        self._style_cb.config(state="readonly")
        self._pace_cb.config(state="readonly")
        self._vary_voice_cb.config(state=tk.NORMAL)
        self._ear_only_cb.config(state=tk.NORMAL)
        if hasattr(self, "_reveal_last_btn"):
            self._reveal_last_btn.config(state=tk.DISABLED)

    def _add_extra_controls(self, ctrl_frame: tk.Frame) -> None:
        ttk.Button(
            ctrl_frame,
            text=t("survival.listening_lab", "🎧 Listening Lab"),
            command=self._open_listening_lab,
        ).pack(side=tk.LEFT, padx=4, pady=6)
        self._add_phrasebook_chip(ctrl_frame)

    def _after_opening_scaffold_resolved(self) -> None:
        super()._after_opening_scaffold_resolved()
        self._setup_phrasebook()

    def _on_user_turn(self, text: str) -> None:
        super()._on_user_turn(text)
        self.refresh_phrasebook_usage()

    def _on_stop(self, discard: bool = False) -> None:
        super()._on_stop(discard=discard)
        self._on_stop_phrasebook()

    def _open_listening_lab(self) -> None:
        from app.ui.listening_lab_window import ListeningLabWindow
        ListeningLabWindow(self.parent_frame.winfo_toplevel())

    def _on_speed_plan_changed(self, plan) -> None:
        if hasattr(self, "_survival_speed_value_label"):
            self._survival_speed_value_label.config(
                text=f"{plan.requested:.2f}×" + (" ⚠" if plan.experimental else ""),
                foreground="#b45309" if plan.experimental else "#3730a3",
            )
        if not hasattr(self, "_listening_status_var"):
            return
        if plan.experimental:
            self._listening_status_var.set(t(
                "survival.experimental_speed_note",
                "⚠ Above {threshold:.1f}× is an experimental extreme challenge and may sound less natural.",
                threshold=1.5,
            ))
        elif self._active_voice_backend == "openai":
            self._listening_status_var.set(t(
                "survival.openai_native_speed_note",
                "OpenAI uses official server speed up to {native:.2f}×; any remainder is applied locally between complete turns.",
                native=1.5,
            ))
        else:
            self._listening_status_var.set(t(
                "survival.gemini_buffered_speed_note",
                "Gemini has no speed field; incoming audio is stretched locally with a short low-latency buffer.",
            ))

    def _resolve_accent(self) -> str:
        key = self._accent_labels.get(self._accent_var.get(), "random")
        if key == "random":
            key = random.choice(list(LISTENING_ACCENTS.keys()))
        return key

    def _build_system_prompt(self) -> str:
        # Surprise mode (or a stale selection) resolves to a concrete random
        # situation here, at session start; the enriched case dict is what gets
        # persisted with the session and seen by the analysis.
        surprise = self._surprise_var.get()
        practice_counts, seen_variant_keys = self._practice_history()
        if surprise:
            situation = choose_novel_situation(
                self._visible_situations(),
                practice_counts=practice_counts,
                preferred_tags=self._adaptive_focus_tags(),
            )
        elif self.current_case and self.current_case.get("scenario_type") == "rapid_fire":
            situation = {"scenario_type": "rapid_fire", "id": RAPID_FIRE_ID}
        else:
            situation = self._find_situation(self._situation_var.get()) or {}

        if situation.get("scenario_type") == "rapid_fire" or situation.get("id") == RAPID_FIRE_ID:
            situation = dict(situation)
            situation["scenario_type"] = "rapid_fire"
            pool = list(self._rapid_fire_pool)
            random.shuffle(pool)
            situation["question_samples"] = pool[:RAPID_FIRE_SAMPLE_SIZE]
        else:
            situation = compose_novel_survival_situation(
                situation,
                personas=self._personas,
                roles=self._roles,
                goals=self._goals,
                twists=self._twists,
                user_states=self._user_states,
                seen_variant_keys=seen_variant_keys,
            )

        # Survival "Advanced Beta" (ledger UI-30): every non-rapid_fire situation
        # is stamped advanced_beta, matching Android's applyAdvancedBetaOptions —
        # a reaction sprint has no scene to transition between, so it is the one
        # exclusion. The menu is precomputed here (filesystem access stays out of
        # prompt_builder, mirroring PromptBuilder.buildSurvivalAdvancedBetaPrompt).
        #
        # A backend without the tool declared (OpenAI Realtime) would have the
        # model ask "shall we go over there?" out loud instead of calling it
        # silently — the feature's anti-goal — so the menu is left empty for
        # one, which makes the beta prompt render byte-for-byte as the plain
        # one (the `advanced_beta` flag itself stays, so the saved session
        # still records where it came from; matches MainViewModel's
        # sceneTransitionsSupported guard).
        advanced_beta = situation.get("scenario_type") != "rapid_fire"
        if advanced_beta:
            from app import api_keys
            backend = queries.get_setting("voice_backend", "gemini")
            supported = supports_scene_transitions(
                backend, self.dev_mode, api_keys.active_key("gemini"))
            situation["scene_transition_menu"] = (
                scene_transition_catalog.load().prompt_block_for(situation.get("category"))
                if supported else ""
            )

        accent = self._resolve_accent()
        style = self._style_labels.get(self._style_var.get(), "natural")
        self._pace_override = self._pace_labels.get(self._pace_var.get())
        realization_hash = hashlib.sha256(
            json.dumps(situation, sort_keys=True, ensure_ascii=False).encode("utf-8")
        ).hexdigest()[:16]

        case = {
            "id": situation.get("id", RAPID_FIRE_ID),
            "patient_name": situation.get("title") or t("survival.rapid_fire_name", "Everyday Reaction Sprint"),
            "survival_mode": True,
            "advanced_beta": advanced_beta,
            "scenario_type": situation.get("scenario_type", "situation"),
            "category": situation.get("category"),
            "setting": public_brief_for(situation),
            "public_brief": public_brief_for(situation),
            "surprise_reveal": surprise_reveal_for(situation),
            # Persist every field that materially shaped the live prompt. This
            # also gives the deterministic keyless/dev client the same opener
            # and rapid-fire sample that the real voice backend received.
            "opener": situation.get("opener"),
            "followups": list(situation.get("followups") or []),
            "spice": situation.get("spice"),
            "question_samples": list(situation.get("question_samples") or []),
            "public_user_context": situation.get("public_user_context"),
            "hidden_scene": situation.get("hidden_scene"),
            "ai_private": situation.get("ai_private"),
            "counterpart_role": situation.get("counterpart_role"),
            "scenario_counterpart_role": situation.get("scenario_counterpart_role"),
            "ai_role_id": situation.get("role_id"),
            "ai_role_label": situation.get("role_label"),
            "role_behavior": situation.get("role_behavior"),
            "user_variant_id": situation.get("user_variant_id"),
            "user_state_id": situation.get("user_state_id"),
            "user_state_label": situation.get("user_state_label"),
            "user_variant_private": situation.get("user_variant_private"),
            "interaction_goal_id": situation.get("interaction_goal_id"),
            "interaction_goal_label": situation.get("interaction_goal_label"),
            "interaction_goal_instruction": situation.get("interaction_goal_instruction"),
            "twist_id": situation.get("twist_id"),
            "twist_label": situation.get("twist_label"),
            "twist_instruction": situation.get("twist_instruction"),
            "ai_persona_id": situation.get("persona_id"),
            "ai_persona_label": situation.get("persona_label"),
            "persona_profile": situation.get("persona_profile"),
            "persona_speaking_style": situation.get("persona_speaking_style"),
            "persona_behavior": situation.get("persona_behavior"),
            "composition_schema_version": situation.get("composition_schema_version"),
            "composition_challenge_axis": situation.get("composition_challenge_axis"),
            "realization_hash": realization_hash,
            "setting_tags": list(situation.get("setting_tags") or []),
            "receptive_skill_tags": situation.get("receptive_skill_tags") or [],
            "productive_skill_tags": situation.get("productive_skill_tags") or [],
            "listening_accent": accent,
            "speech_style": style,
            "playback_speed": self._current_playback_speed(),
            "listening_transcript_hidden": self._ear_only_var.get(),
            "surprise_mode": surprise,
            # The AI always opens in this tab — like real life, where the
            # situation happens TO you.
            "kickoff_text": (
                "(You are already in the scene together. Open the conversation "
                "now with your opening line, exactly as your instructions describe.)"
            ),
        }
        self.current_case = case
        self._last_hidden_ai_turn = None
        self._surprise_revealed = not surprise
        if not surprise and situation.get("scenario_type") != "rapid_fire":
            shown = public_brief_for(situation)
            user_context = situation.get("public_user_context")
            if user_context:
                shown = f"{shown} Context: {user_context}"
            self._desc_var.set("📍 " + shown)
        if advanced_beta:
            return build_survival_advanced_beta_prompt(situation, accent=accent, style=style)
        return build_survival_prompt(situation, accent=accent, style=style)

    def _extra_voice_config(self) -> dict:
        if not self._vary_voice_var.get() or self.dev_mode:
            return {}
        backend = queries.get_setting("voice_backend", "gemini")
        voices = BACKEND_VOICES.get(backend)
        if not voices:
            return {}
        return {"voice_name": random.choice(voices)}

    def _should_display_transcript_turn(self, role: str, text: str, turn_index: int) -> bool:
        # Dev/keyless demo has no playable AI audio; hiding its text would make
        # the session impossible rather than creating a listening challenge.
        typed_only = self.dev_mode or queries.get_setting("voice_backend", "gemini") == "demo"
        # [SCENE CHANGE] stage directions (ledger UI-30) are never ear-hidden —
        # they are not something the partner said, so there is nothing to
        # listen for (matches Android excluding NARRATOR_ROLE from the
        # ear-only reveal / is_partner_turn).
        if role == "user" or role == NARRATOR_ROLE or typed_only or not self._ear_only_var.get():
            return True
        self._last_hidden_ai_turn = (turn_index, text)
        if hasattr(self, "_reveal_last_btn") and getattr(self, "_running", False):
            self._reveal_last_btn.config(state=tk.NORMAL)
        self._listening_status_var.set(t(
            "survival.line_hidden",
            "🙉 AI line hidden — respond from what you heard, or reveal the last line.",
        ))
        return False

    def _on_patient_turn(self, text: str) -> None:
        # Surprise mode: reveal where the learner actually is right after the
        # AI's first line, so they can orient without being pre-briefed.
        if not getattr(self, "_surprise_revealed", True):
            self._surprise_revealed = True
            case = self.current_case or {}
            title = case.get("patient_name", "")
            setting = case.get("surprise_reveal") or case.get("setting", "")
            user_context = case.get("public_user_context")
            if user_context:
                setting = f"{setting} Context: {user_context}"
            if title or setting:
                self._append_system_message(
                    t("survival.surprise_reveal", "🎁 Situation: {title} — {setting}",
                      title=title, setting=setting)
                )

