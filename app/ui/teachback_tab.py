"""Lecture Teach-back tab (Feynman mode).

Paste lecture material → optionally condense it (own API key, or copy a prompt
into your own AI subscription and paste the outline back) → pick a persona →
teach the material aloud. The voice session only ever sees what is in the
material box, so condensing is always under the student's control.
"""
import threading
import tkinter as tk
from app.ui import theme
from tkinter import ttk, messagebox

from app.i18n import t
from app.ui.session_base import SessionBase
from app.analysis import teachback
from app.analysis.prompt_builder import build_patient_prompt
from app.utils.youtube import extract_video_id, fetch_transcript


class TeachbackTab(SessionBase):
    def __init__(self, parent: ttk.Notebook, dev_mode: bool = False):
        self.frame = tk.Frame(parent, bg=theme.PALETTE["bg"])
        super().__init__(self.frame, dev_mode=dev_mode)
        self.mode = "teachback"
        self._personas = teachback.load_personas()
        self._build_ui()
        self._on_persona_change()

    # ── UI ────────────────────────────────────────────────────────────────────

    def _build_ui(self) -> None:
        ctrl = tk.Frame(self.frame, bg="#f3f4f6", relief=tk.FLAT, bd=0, highlightbackground="#e5e7eb", highlightthickness=1)
        ctrl.pack(fill=tk.X, padx=6, pady=4)

        tk.Label(ctrl, text=t("teachback.listener_label", "Listener:"), bg="#f3f4f6", font=("Segoe UI", 10)).grid(
            row=0, column=0, padx=8, pady=(6, 2), sticky="nw")
        self._persona_var = tk.StringVar()
        names = [p.get("name", "?") for p in self._personas]
        self._persona_cb = ttk.Combobox(
            ctrl, textvariable=self._persona_var, values=names, width=35, state="readonly")
        if names:
            self._persona_cb.current(0)
        self._persona_cb.grid(row=0, column=1, padx=4, pady=(6, 2), sticky="w")
        self._persona_cb.bind("<<ComboboxSelected>>", self._on_persona_change)

        self._persona_desc = tk.Label(
            ctrl, text="", bg="#f3f4f6", font=("Segoe UI", 9), foreground="#6b7280",
            wraplength=520, justify=tk.LEFT)
        self._persona_desc.grid(row=0, column=2, padx=8, pady=(6, 2), sticky="w")
        ctrl.columnconfigure(2, weight=1)

        # Material box + ingest buttons
        btn_col = tk.Frame(ctrl, bg="#f3f4f6")
        btn_col.grid(row=1, column=0, padx=8, pady=(4, 6), sticky="nw")
        tk.Label(btn_col, text=t("teachback.material_label", "Lecture material:"), bg="#f3f4f6",
                 font=("Segoe UI", 10)).pack(anchor="w")
        self._yt_btn = ttk.Button(btn_col, text=t("teachback.fetch_yt_btn", "🎬 Fetch YT transcript"),
                                  command=self._fetch_yt_transcript)
        self._yt_btn.pack(anchor="w", pady=(4, 0), fill=tk.X)
        self._condense_btn = ttk.Button(btn_col, text=t("teachback.condense_btn", "✨ Condense (my API key)"),
                                        command=self._condense_via_api)
        self._condense_btn.pack(anchor="w", pady=(4, 0), fill=tk.X)
        ttk.Button(btn_col, text=t("teachback.copy_prompt_btn", "📋 Copy prompt for my AI"),
                   command=self._copy_condense_prompt).pack(anchor="w", pady=(4, 0), fill=tk.X)

        mat_frame = tk.Frame(ctrl)
        mat_frame.grid(row=1, column=1, columnspan=2, padx=4, pady=(4, 2), sticky="nsew")
        self._material_text = tk.Text(mat_frame, height=9, font=("Segoe UI", 10), wrap=tk.WORD)
        sb = ttk.Scrollbar(mat_frame, command=self._material_text.yview)
        self._material_text.configure(yscrollcommand=sb.set)
        sb.pack(side=tk.RIGHT, fill=tk.Y)
        self._material_text.pack(fill=tk.BOTH, expand=True)

        self._status_var = tk.StringVar(value=(
            "Paste today's lecture notes / slide text here (any length, Korean or English), "
            "or fetch a YouTube transcript. Long material? Condense it first — with your API "
            "key, or for free via your own AI subscription (copy the prompt, paste its "
            "outline back here over the raw text)."
        ))
        tk.Label(ctrl, textvariable=self._status_var, bg="#f3f4f6",
                 font=("Segoe UI", 8), foreground="#6b7280",
                 wraplength=760, justify=tk.LEFT).grid(
            row=2, column=1, columnspan=2, padx=4, pady=(0, 6), sticky="w")

        session_container = tk.Frame(self.frame)
        session_container.pack(fill=tk.BOTH, expand=True)
        self._build_session_ui(session_container)

    def _on_persona_change(self, event=None) -> None:
        persona = self._current_persona()
        if not persona:
            self.current_case = None
            self.current_eval = None
            return
        self._persona_desc.config(text=persona.get("description", ""))
        # Placeholder case (no material yet) so the checklist / phrase helper
        # reflect the persona before the session; rebuilt with the real
        # material in _build_system_prompt.
        self.current_case = teachback.build_teachback_case(persona, "")
        self.current_eval = teachback.load_teachback_eval()
        self.refresh_phrase_helper()

    def _current_persona(self) -> dict | None:
        idx = self._persona_cb.current()
        if idx < 0 or idx >= len(self._personas):
            return None
        return self._personas[idx]

    def _material(self) -> str:
        return self._material_text.get("1.0", tk.END).strip()

    # ── Ingest paths ──────────────────────────────────────────────────────────

    def _fetch_yt_transcript(self) -> None:
        url = self._material()
        video_id = extract_video_id(url)
        if not video_id:
            messagebox.showwarning(
                "Invalid URL", "Paste a YouTube URL into the material box first.")
            return
        self._yt_btn.config(state=tk.DISABLED, text=t("teachback.fetching", "Fetching…"))

        def worker():
            try:
                transcript = fetch_transcript(video_id, "auto")
                self.parent_frame.after(0, lambda: self._on_ingest_done(
                    transcript, t("teachback.transcript_fetched", "Transcript fetched — condense it before starting."),
                    self._yt_btn, "🎬 Fetch YT transcript"))
            except Exception as e:
                self.parent_frame.after(0, lambda msg=str(e): self._on_ingest_error(
                    msg, self._yt_btn, "🎬 Fetch YT transcript"))

        threading.Thread(target=worker, daemon=True).start()

    def _condense_via_api(self) -> None:
        material = self._material()
        if len(material) < 200:
            messagebox.showinfo(
                t("teachback.condense_title", "Condense"),
                t("teachback.condense_too_short",
                  "The material box looks empty or very short — paste the "
                  "lecture material first (condensing only pays off for longer text)."))
            return
        self._condense_btn.config(state=tk.DISABLED, text=t("teachback.condensing", "Condensing…"))

        def worker():
            try:
                outline, usage = teachback.condense_via_api(material)
                note = (f"Condensed ({usage.get('input_tokens', 0)} in / "
                        f"{usage.get('output_tokens', 0)} out tokens). Review/edit the "
                        "outline, then press ● Start.")
                self.parent_frame.after(0, lambda: self._on_ingest_done(
                    outline, note, self._condense_btn, "✨ Condense (my API key)"))
            except Exception as e:
                self.parent_frame.after(0, lambda msg=str(e): self._on_ingest_error(
                    msg, self._condense_btn, "✨ Condense (my API key)"))

        threading.Thread(target=worker, daemon=True).start()

    def _copy_condense_prompt(self) -> None:
        material = self._material()
        if not material:
            messagebox.showinfo(
                "Copy Prompt", "Paste the lecture material into the box first — the "
                "copied prompt includes it.")
            return
        prompt = teachback.build_clipboard_prompt(material)
        self.frame.clipboard_clear()
        self.frame.clipboard_append(prompt)
        self._status_var.set(
            "Prompt copied. Paste it into your own AI (ChatGPT/Claude/Gemini chat), then "
            "paste the outline it returns back into the box above, REPLACING the raw text."
        )
        messagebox.showinfo(
            "Copy Prompt",
            "Condense-prompt copied to the clipboard (lecture material included).\n\n"
            "1. Paste it into your own AI subscription's chat.\n"
            "2. Copy the outline it returns.\n"
            "3. Paste that outline back into the material box, replacing the raw text.\n"
            "4. Press ● Start.",
        )

    def _on_ingest_done(self, text: str, note: str, btn: ttk.Button, label: str) -> None:
        self._material_text.delete("1.0", tk.END)
        self._material_text.insert("1.0", text)
        btn.config(state=tk.NORMAL, text=label)
        self._status_var.set(note)

    def _on_ingest_error(self, error: str, btn: ttk.Button, label: str) -> None:
        btn.config(state=tk.NORMAL, text=label)
        messagebox.showerror(t("common.error_title", "Error"), error)

    # ── Session hooks ─────────────────────────────────────────────────────────

    def _on_start(self) -> None:
        if not self._material():
            messagebox.showwarning(
                "No material", "Paste (or fetch) the lecture material you want to "
                "teach before starting.")
            return
        if len(self._material()) > teachback.CONDENSE_RECOMMENDED_OVER:
            if not messagebox.askyesno(
                "Material is long",
                "The material is quite long for a live voice session. Condensing it "
                "first gives the AI a much better grip on it (and costs less).\n\n"
                "Start anyway with the raw material?",
            ):
                return
        super()._on_start()

    def _build_system_prompt(self) -> str:
        persona = self._current_persona() or {}
        self.current_case = teachback.build_teachback_case(persona, self._material())
        return build_patient_prompt(self.current_case)
