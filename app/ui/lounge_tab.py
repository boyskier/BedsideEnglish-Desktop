import json
import os
import threading
import tkinter as tk
from app.ui import theme
from tkinter import ttk, messagebox

import config
from app.i18n import t
from app.ui.session_base import SessionBase
from app.ui.phrasebook_session_mixin import PhrasebookSessionMixin
from app.ui.widgets import PlaceholderText, SegmentedControl
from app.ui.free_talk_panel import FreeTalkPanel
from app.analysis import free_talk
from app.analysis.prompt_builder import build_lounge_prompt
from app.utils.youtube import extract_video_id, fetch_transcript


class LoungeTab(PhrasebookSessionMixin, SessionBase):
    def __init__(self, parent: ttk.Notebook, dev_mode: bool = False):
        self.frame = tk.Frame(parent, bg=theme.PALETTE["bg"])
        super().__init__(self.frame, dev_mode=dev_mode)
        self.mode = "lounge"
        self._scenarios: dict[str, dict] = {}
        # Free Talk rides on the Lounge plumbing (mode "lounge", the everyday
        # score domain, History's Lounge filter) but is not one of the Lounge's
        # scenarios: Android lifts it out of the scenario list and gives it its
        # own tile + panel, and so does this tab (the segment switch below).
        self._free_talk_scenario = free_talk.load_scenario()
        self._free_talk_active = False
        self._load_scenarios()
        self._build_ui()
        self._on_scenario_change()

    def _load_scenarios(self) -> None:
        lounge_dir = os.path.join(config.CASES_DIR, "lounge")
        if not os.path.isdir(lounge_dir):
            return
        for fname in sorted(os.listdir(lounge_dir)):
            if fname.endswith(".json"):
                path = os.path.join(lounge_dir, fname)
                try:
                    with open(path, encoding="utf-8") as f:
                        data = json.load(f)
                    if free_talk.is_free_talk(data):
                        continue  # has its own entry — see FreeTalkPanel
                    self._scenarios[data["name"]] = data
                except Exception:
                    pass

    def _load_eval(self, template_name: str) -> dict | None:
        path = os.path.join(config.EVAL_DIR, f"{template_name}.json")
        if os.path.exists(path):
            with open(path, encoding="utf-8") as f:
                return json.load(f)
        return None

    def _build_ui(self) -> None:
        # Two ways into this tab: an authored Lounge scenario, or Free Talk.
        switch_row = tk.Frame(self.frame, bg=theme.PALETTE["bg"])
        switch_row.pack(fill=tk.X, padx=6, pady=(6, 0))
        self._segment = SegmentedControl(
            switch_row,
            [t("lounge.segment_scenarios", "Lounge scenarios"),
             t("tab.free_talk", free_talk.TILE_LABEL)],
            command=self._on_segment,
        )
        self._segment.pack(side=tk.LEFT)
        self._segment_hint = tk.Label(
            switch_row, text=t("free_talk.tile_description", free_talk.TILE_DESCRIPTION),
            font=theme.font(9), bg=theme.PALETTE["bg"], fg=theme.PALETTE["text_muted"])
        self._segment_hint.pack(side=tk.LEFT, padx=(12, 0))

        self._setup_host = tk.Frame(self.frame, bg=theme.PALETTE["bg"])
        self._setup_host.pack(fill=tk.X)
        self._free_talk_panel = FreeTalkPanel(
            self._setup_host, self._free_talk_scenario, on_start=self._on_start)

        # Header controls
        ctrl_frame = tk.Frame(self._setup_host, bg="#f3f4f6", relief=tk.FLAT, bd=0, highlightbackground="#e5e7eb", highlightthickness=1)
        ctrl_frame.pack(fill=tk.X, padx=6, pady=4)
        self._scenario_ctrl_frame = ctrl_frame

        tk.Label(ctrl_frame, text=t("lounge.scenario_label", "Scenario:"), bg="#f3f4f6", font=("Segoe UI", 10)).grid(
            row=0, column=0, padx=8, pady=6, sticky="w")
        
        scenario_names = list(self._scenarios.keys())
        self._scenario_var = tk.StringVar()
        if scenario_names:
            self._scenario_var.set(scenario_names[0])
            
        self._scenario_cb = ttk.Combobox(
            ctrl_frame, textvariable=self._scenario_var, values=scenario_names, width=35, state="readonly"
        )
        self._scenario_cb.grid(row=0, column=1, padx=4, pady=6, sticky="w")
        self._scenario_cb.bind("<<ComboboxSelected>>", self._on_scenario_change)

        # Context Input
        context_header = tk.Frame(ctrl_frame, bg="#f3f4f6")
        context_header.grid(row=1, column=0, padx=8, pady=(6, 0), sticky="nw")
        
        tk.Label(context_header, text=t("lounge.context_label", "Context / Topic:"), bg="#f3f4f6", font=("Segoe UI", 10)).pack(anchor="w")

        self._fetch_btn = ttk.Button(context_header, text=t("lounge.fetch_yt_btn", "Fetch YT Transcript"), command=self._fetch_yt_transcript)
        self._fetch_btn.pack(anchor="w", pady=(4, 0))
        
        self._context_text = PlaceholderText(ctrl_frame, height=4, font=("Segoe UI", 10), wrap=tk.WORD)
        self._context_text.grid(row=1, column=1, padx=4, pady=6, sticky="ew")
        
        ctrl_frame.columnconfigure(1, weight=1)

        # Session area
        session_container = tk.Frame(self.frame)
        session_container.pack(fill=tk.BOTH, expand=True)
        self._build_session_ui(session_container)

    # ── Free Talk (Android: PracticeTabKey.FREE_TALK + FreeTalkPanel) ────────

    def show_free_talk(self) -> None:
        """Switch the setup area to the Free Talk panel (Everyday home card)."""
        self._segment.select(1)

    def show_scenarios(self) -> None:
        self._segment.select(0)

    def _on_segment(self, index: int) -> None:
        want_free_talk = index == 1
        if getattr(self, "_running", False):
            # The setup is locked while a conversation is live.
            self._segment.select(1 if self._free_talk_active else 0, invoke=False)
            return
        self._free_talk_active = want_free_talk
        if want_free_talk:
            self._scenario_ctrl_frame.pack_forget()
            self._free_talk_panel.pack(fill=tk.X, padx=6, pady=4)
            self._load_free_talk_case()
        else:
            self._free_talk_panel.pack_forget()
            self._scenario_ctrl_frame.pack(fill=tk.X, padx=6, pady=4)
            self._on_scenario_change()

    def _load_free_talk_case(self) -> None:
        """Compose the session case from the panel's current topic.

        ``compose_session_case`` puts the built prompt in ``persona_override``,
        the title in ``case_name`` and the topic in ``free_talk_topic`` — the
        snapshot the analysis note later reads the topic from.
        """
        scenario = self._free_talk_scenario
        # The scene-phrases preview lives in the panel for Free Talk, so the
        # shared aids-pane preview must not show a second copy.
        self._clear_phrasebook_frame()
        if not scenario:
            self.current_case = None
            self.current_eval = None
            return
        _case_id, _case_name, case = free_talk.compose_session_case(
            scenario, self._free_talk_panel.topic,
            previewed=self._free_talk_panel.preview_opened,
        )
        self.current_case = case
        self.current_eval = self._load_eval(
            scenario.get("eval_template") or free_talk.EVAL_TEMPLATE)

    def _on_start(self) -> None:
        if self._free_talk_active:
            # Re-compose at the last moment: the topic box may have changed
            # since the panel was opened.
            self._load_free_talk_case()
        super()._on_start()

    def _session_display_name(self, case_snapshot: dict) -> str:
        if free_talk.is_free_talk(case_snapshot) and case_snapshot.get("case_name"):
            return str(case_snapshot["case_name"])
        return super()._session_display_name(case_snapshot)

    def _on_session_running_changed(self, running: bool) -> None:
        super()._on_session_running_changed(running)
        try:
            self._free_talk_panel.set_enabled(not running)
            # The setup folds to one line while the conversation is live, so
            # the transcript gets the tab's height.
            self._free_talk_panel.set_compact(running and self._free_talk_active)
        except (AttributeError, tk.TclError):
            pass

    def _transcript_role_label(self, role: str) -> str:
        # The Lounge partner is a conversation partner, never a patient.
        if role in ("patient", "interviewer"):
            return t("session.partner_label", "PARTNER")
        return super()._transcript_role_label(role)

    def _on_scenario_change(self, event=None) -> None:
        name = self._scenario_var.get()
        scenario = self._scenarios.get(name)
        if not scenario:
            self.current_case = None
            self.current_eval = None
            self.refresh_phrasebook_preview()
            return

        self.current_case = dict(scenario)
        self.current_case["case_name"] = name  # For UI display in History

        eval_tpl = scenario.get("eval_template", "lounge")
        self.current_eval = self._load_eval(eval_tpl)
        self.refresh_phrasebook_preview()

        # Auto-fill some hints based on mode
        stype = scenario.get("scenario_type", "")

        if stype == "article":
            self._context_text.set_placeholder(t("lounge.youtube_placeholder", "Paste a YouTube link or article text here..."))
            self._fetch_btn.pack(anchor="w", pady=(4, 0))
        else:
            self._fetch_btn.pack_forget()

        if stype == "debate":
            self._context_text.set_placeholder(t("lounge.topic_placeholder", "Enter a controversial topic (e.g., 'Universal healthcare should be mandatory')."))
        elif stype == "casual":
            self._context_text.set_placeholder(t("lounge.restaurant_placeholder", "I just went to a great Italian restaurant this weekend."))
        elif stype == "conflict":
            self._context_text.set_placeholder(t("lounge.nurse_placeholder", "You are an ICU nurse who is angry because I (the resident) took too long to put in the orders."))
        
        # Clear any existing text so placeholder shows up
        self._context_text.set_text("")

    def _fetch_yt_transcript(self) -> None:
        url = self._context_text.get_text().strip()
        video_id = extract_video_id(url)
        if not video_id:
            messagebox.showwarning(t("lounge.invalid_url_title", "Invalid URL"), t("lounge.invalid_url_body", "Please paste a valid YouTube URL in the text box first."))
            return

        self._fetch_btn.config(state=tk.DISABLED, text=t("lounge.fetching", "Fetching..."))

        def worker():
            try:
                transcript = fetch_transcript(video_id, "auto")
                self.parent_frame.after(0, lambda: self._on_fetch_success(transcript))
            except Exception as e:
                self.parent_frame.after(0, lambda msg=str(e): self._on_fetch_error(msg))
        
        threading.Thread(target=worker, daemon=True).start()

    def _on_fetch_success(self, transcript: str) -> None:
        self._context_text.set_text(transcript)
        self._fetch_btn.config(state=tk.NORMAL, text=t("lounge.fetch_yt_btn", "Fetch YT Transcript"))
        messagebox.showinfo(t("common.success_title", "Success"), t("lounge.transcript_fetched", "Transcript fetched successfully. You can review/edit it before starting the session."))

    def _on_fetch_error(self, error: str) -> None:
        self._fetch_btn.config(state=tk.NORMAL, text=t("lounge.fetch_yt_btn", "Fetch YT Transcript"))
        messagebox.showerror(t("common.error_title", "Error"), t("lounge.fetch_error", "Could not fetch transcript:\n{error}", error=error))

    def _build_system_prompt(self) -> str:
        if not self.current_case:
            return "You are a helpful conversational partner."

        # Free Talk carries its whole prompt (topic included) in the composed
        # case; the Lounge context box belongs to the authored scenarios.
        context_text = "" if self._free_talk_active else self._context_text.get_text().strip()

        return build_lounge_prompt(self.current_case, context_text)

    def _add_extra_controls(self, ctrl_frame: tk.Frame) -> None:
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
