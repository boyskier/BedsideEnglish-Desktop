import json
import os
import threading
import tkinter as tk
from app.ui import theme
from tkinter import ttk, messagebox

import config
from app.i18n import t
from app.ui.session_base import SessionBase
from app.analysis.prompt_builder import build_lounge_prompt
from app.utils.youtube import extract_video_id, fetch_transcript

class PlaceholderText(tk.Text):
    def __init__(self, master=None, placeholder="", placeholder_color="gray", **kwargs):
        super().__init__(master, **kwargs)
        self.placeholder = placeholder
        self.placeholder_color = placeholder_color
        self.default_fg_color = self.cget("fg")
        self._is_placeholder = False

        self.bind("<FocusIn>", self._on_focus_in)
        self.bind("<FocusOut>", self._on_focus_out)
        self._show_placeholder()

    def set_placeholder(self, text):
        self.placeholder = text
        if self._is_placeholder or not self.get("1.0", "end-1c").strip():
            self._show_placeholder()

    def _show_placeholder(self, event=None):
        if not self.placeholder: return
        self.delete("1.0", tk.END)
        self.insert("1.0", self.placeholder)
        self.config(fg=self.placeholder_color)
        self._is_placeholder = True

    def _on_focus_in(self, event):
        if self._is_placeholder:
            self.delete("1.0", tk.END)
            self.config(fg=self.default_fg_color)
            self._is_placeholder = False

    def _on_focus_out(self, event):
        if not self.get("1.0", "end-1c").strip():
            self._show_placeholder()

    def get_text(self):
        if self._is_placeholder:
            return ""
        return self.get("1.0", "end-1c")

    def set_text(self, text):
        self.delete("1.0", tk.END)
        self.config(fg=self.default_fg_color)
        self._is_placeholder = False
        self.insert("1.0", text)
        if not text.strip():
            self._show_placeholder()

class LoungeTab(SessionBase):
    def __init__(self, parent: ttk.Notebook, dev_mode: bool = False):
        self.frame = tk.Frame(parent, bg=theme.PALETTE["bg"])
        super().__init__(self.frame, dev_mode=dev_mode)
        self.mode = "lounge"
        self._scenarios: dict[str, dict] = {}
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
        # Header controls
        ctrl_frame = tk.Frame(self.frame, bg="#f3f4f6", relief=tk.FLAT, bd=0, highlightbackground="#e5e7eb", highlightthickness=1)
        ctrl_frame.pack(fill=tk.X, padx=6, pady=4)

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

    def _on_scenario_change(self, event=None) -> None:
        name = self._scenario_var.get()
        scenario = self._scenarios.get(name)
        if not scenario:
            self.current_case = None
            self.current_eval = None
            return

        self.current_case = dict(scenario)
        self.current_case["case_name"] = name  # For UI display in History
        
        eval_tpl = scenario.get("eval_template", "lounge")
        self.current_eval = self._load_eval(eval_tpl)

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
                self.parent_frame.after(0, lambda: self._on_fetch_error(str(e)))
        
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
        
        context_text = self._context_text.get_text().strip()
            
        return build_lounge_prompt(self.current_case, context_text)
