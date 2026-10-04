"""UI-08 · Import a Conversation tab (docs/parity/specs/UI-08.md).

Paste a conversation already had elsewhere (ChatGPT/Gemini voice mode, notes)
and run it through the same analysis/checklist/SRS pipeline as a live
session. A tab (not a Toplevel) since desktop is already tab-structured and
the post-analysis flow must land in the same Feedback window as every other
mode. Android reaches this via the OS share sheet too; desktop has no share
sheet, so paste + this tab is the only entry point (§진입점 데스크톱 대응).
"""
from __future__ import annotations

import threading
import tkinter as tk
from tkinter import ttk

from app.analysis import transcript_import
from app.analysis import transcript_import_parser as parser
from app.i18n import t
from app.ui import theme
from app.ui.widgets import CollapsibleSection, PlaceholderText

_DOMAIN_LABELS = (
    (transcript_import.CLINICAL, "import.domain_clinical", "Patient Encounter"),
    (transcript_import.SURVIVAL, "import.domain_survival", "Survival English"),
    (transcript_import.INTERVIEW, "import.domain_interview", "Residency Interview"),
)


class ImportTranscriptTab:
    def __init__(self, parent: ttk.Notebook, dev_mode: bool = False):
        self.frame = tk.Frame(parent, bg=theme.PALETTE["bg"])
        self.dev_mode = dev_mode
        self._on_feedback_close = None  # injected by MainWindow, like every session tab
        self._domain_var = tk.StringVar(value=transcript_import.CLINICAL)
        self._speaker_order_var = tk.StringVar(value=parser.LEARNER_FIRST)
        self._error_text: str | None = None
        # _render_form() destroys and recreates the paste box on every state
        # change (error, analyzing→form again); this is the pasted text's
        # only home in between, so a retry after a failed analysis doesn't
        # make the learner re-paste.
        self._text_value = ""
        self._domain_cards: dict[str, tk.Frame] = {}
        self._build_shell()
        self._render_form()

    # ── shell: a persistent scroll host so _render_form can rebuild freely ──

    def _build_shell(self) -> None:
        from app.ui.widgets import ScrollableFrame
        p = theme.PALETTE
        self._scroll = ScrollableFrame(self.frame, bg=p["bg"])
        self._scroll.pack(fill=tk.BOTH, expand=True)
        self._body = self._scroll.scrollable_frame

    def _clear_body(self) -> None:
        for child in self._body.winfo_children():
            child.destroy()

    # ── form state ────────────────────────────────────────────────────────

    def _render_form(self) -> None:
        p = theme.PALETTE
        self._clear_body()

        tk.Label(self._body, text=t("import.subtitle",
                                    "Paste a conversation you've already had "
                                    "elsewhere and get it scored."),
                 font=theme.font(9), bg=p["bg"], fg=p["text_muted"],
                 wraplength=640, justify=tk.LEFT, anchor="w").pack(
            fill=tk.X, padx=16, pady=(16, 8))

        why = CollapsibleSection(
            self._body, t("import.why_this_helps_title", "Why import here?"),
            expanded=False, bg=p["bg"])
        why.pack(fill=tk.X, padx=16, pady=(0, 12))
        tk.Label(why.body, text=t("import.why_this_helps_body",
                                  "The conversation itself can be free — what "
                                  "this app sells is scoring it against a "
                                  "clinical/interview rubric and adding it to "
                                  "your SRS and history in one place."),
                 font=theme.font(9), bg=p["bg"], fg=p["text"], wraplength=600,
                 justify=tk.LEFT, anchor="w").pack(fill=tk.X, pady=(4, 0))

        tk.Label(self._body, text=t("import.domain_label", "Score this as:"),
                 font=theme.font(10, "bold"), bg=p["bg"], fg=p["text"],
                 anchor="w").pack(fill=tk.X, padx=16, pady=(4, 4))
        domain_row = tk.Frame(self._body, bg=p["bg"])
        domain_row.pack(fill=tk.X, padx=16, pady=(0, 12))
        self._domain_cards = {}
        for wire_value, label_key, default_label in _DOMAIN_LABELS:
            card = tk.Frame(domain_row, bg=p["bg"], highlightbackground=p["border"],
                            highlightthickness=1)
            card.pack(side=tk.LEFT, padx=(0, 8))
            ttk.Radiobutton(card, text=t(label_key, default_label),
                           value=wire_value, variable=self._domain_var,
                           command=self._on_domain_change).pack(padx=10, pady=6)
            self._domain_cards[wire_value] = card
        self._on_domain_change()

        tk.Label(self._body, text=t("import.paste_label", "Paste the conversation"),
                 font=theme.font(10, "bold"), bg=p["bg"], fg=p["text"],
                 anchor="w").pack(fill=tk.X, padx=16, pady=(0, 2))
        tk.Label(self._body, text=t("import.paste_hint",
                                    "Speaker labels like \"You:\" / \"AI:\" help "
                                    "but aren't required."),
                 font=theme.font(8), bg=p["bg"], fg=p["text_muted"],
                 anchor="w").pack(fill=tk.X, padx=16, pady=(0, 4))
        text_frame = tk.Frame(self._body, bg=p["bg"])
        text_frame.pack(fill=tk.X, padx=16)
        self._paste_text = PlaceholderText(
            text_frame, height=12, font=theme.font(10), wrap=tk.WORD,
            placeholder=t("import.paste_placeholder",
                         "You: I've had this cough for about a week...\n"
                         "AI: I'm sorry to hear that. Has it been dry or "
                         "productive?"))
        sb = ttk.Scrollbar(text_frame, command=self._paste_text.yview)
        self._paste_text.configure(yscrollcommand=sb.set)
        sb.pack(side=tk.RIGHT, fill=tk.Y)
        self._paste_text.pack(fill=tk.BOTH, expand=True)
        if self._text_value:
            self._paste_text.set_text(self._text_value)
        # The widget's own placeholder/restore .insert() above already left a
        # pending "modified" flag — clear it before binding, or that stale
        # flag fires (once this render's update() loop gets to it) and wipes
        # whatever state this very render just set (e.g. a submit error).
        self._paste_text.edit_modified(False)
        self._paste_text.bind("<<Modified>>", self._on_text_change)

        self._speaker_panel = tk.Frame(self._body, bg=p["surface_alt"])
        # Packed/unpacked by _refresh_speaker_panel — never both-or-nothing
        # guessed at build time, since it depends on the pasted text itself.

        self._error_label = tk.Label(self._body, text="", font=theme.font(9),
                                     bg=p["bg"], fg=p["danger"], wraplength=600,
                                     justify=tk.LEFT, anchor="w")

        self._analyze_btn = ttk.Button(
            self._body, text=t("import.analyze_button", "Analyze"),
            style=theme.SUCCESS_BUTTON, command=self._on_analyze)
        self._analyze_btn.pack(anchor="w", padx=16, pady=(12, 20))

        self._refresh_speaker_panel()
        self._sync_analyze_state()

    def _on_domain_change(self) -> None:
        p = theme.PALETTE
        selected = self._domain_var.get()
        for wire_value, card in self._domain_cards.items():
            card.config(bg=(p["brand_tint"] if wire_value == selected else p["bg"]))
            for child in card.winfo_children():
                try:
                    child.config(background=card.cget("bg"))
                except tk.TclError:
                    pass  # ttk widgets ignore a raw tk background option

    def _pasted_text(self) -> str:
        return self._paste_text.get_text().strip()

    def _on_text_change(self, _event=None) -> None:
        self._paste_text.edit_modified(False)
        current = self._pasted_text()
        if current == self._text_value:
            # A rebuild seeds the fresh widget with self._text_value via
            # set_text(), which is itself an "edit" and can leave a second
            # <<Modified>> queued even after the reset above (Tk does not
            # guarantee edits made while already-modified collapse to one
            # event) — that spurious fire must not re-clear a submit error
            # the very same rebuild just set.
            return
        self._text_value = current
        if self._error_text is not None:
            self._error_text = None
            self._error_label.pack_forget()
        self._refresh_speaker_panel()
        self._sync_analyze_state()

    def _sync_analyze_state(self) -> None:
        self._analyze_btn.config(
            state=(tk.NORMAL if self._pasted_text() else tk.DISABLED))

    # ── speaker-order panel (§UI-08 핵심 판단: only when labels are absent) ──

    def _refresh_speaker_panel(self) -> None:
        text = self._pasted_text()
        show = bool(text) and not parser.has_speaker_labels(text)
        if not show:
            self._speaker_panel.pack_forget()
            return
        for child in self._speaker_panel.winfo_children():
            child.destroy()
        p = theme.PALETTE
        inner = tk.Frame(self._speaker_panel, bg=p["surface_alt"])
        inner.pack(fill=tk.X, padx=14, pady=10)
        tk.Label(inner, text=t("import.speaker_order_title", "Who spoke first?"),
                 font=theme.font(9, "bold"), bg=p["surface_alt"], fg=p["text"],
                 anchor="w").pack(fill=tk.X)
        tk.Label(inner, text=t("import.speaker_order_note",
                              "No speaker labels found — pick who's turn "
                              "comes first so the right side gets scored."),
                 font=theme.font(8), bg=p["surface_alt"], fg=p["text_muted"],
                 wraplength=560, justify=tk.LEFT, anchor="w").pack(
            fill=tk.X, pady=(2, 6))

        chip_row = tk.Frame(inner, bg=p["surface_alt"])
        chip_row.pack(fill=tk.X)
        ttk.Radiobutton(chip_row, text=t("import.speaker_order_me", "Me"),
                       value=parser.LEARNER_FIRST, variable=self._speaker_order_var,
                       command=self._on_speaker_order_change).pack(side=tk.LEFT,
                                                                   padx=(0, 12))
        ttk.Radiobutton(chip_row, text=t("import.speaker_order_them", "Them"),
                       value=parser.OTHER_FIRST, variable=self._speaker_order_var,
                       command=self._on_speaker_order_change).pack(side=tk.LEFT)

        self._preview_frame = tk.Frame(inner, bg=p["surface_alt"])
        self._preview_frame.pack(fill=tk.X, pady=(8, 0))
        self._render_preview()
        self._speaker_panel.pack(fill=tk.X, padx=16, pady=(0, 12))

    def _on_speaker_order_change(self) -> None:
        self._render_preview()

    def _render_preview(self) -> None:
        for child in self._preview_frame.winfo_children():
            child.destroy()
        p = theme.PALETTE
        turns = parser.parse(self._pasted_text(), self._speaker_order_var.get())
        for turn in turns[:2]:
            is_learner = turn.get("role") == parser.LEARNER_ROLE
            prefix = (t("import.speaker_order_me", "Me")
                     if is_learner else t("import.speaker_order_them", "Them"))
            snippet = str(turn.get("text") or "")[:60]
            tk.Label(self._preview_frame, text=f"{prefix}: {snippet}",
                     font=theme.font(9, "bold" if is_learner else None),
                     bg=p["surface_alt"], fg=p["text"], anchor="w").pack(
                fill=tk.X)

    # ── analyze ───────────────────────────────────────────────────────────

    def _on_analyze(self) -> None:
        text = self._pasted_text()
        if not text:
            return
        # Snapshot every Tk-variable read up front: the worker below runs on a
        # background thread, and Tkinter variables/widgets are not safe to
        # touch from any thread but the one running the main loop.
        domain = self._domain_var.get()
        speaker_order = self._speaker_order_var.get()
        self._show_analyzing()

        def worker():
            try:
                result = transcript_import.import_transcript(
                    domain, text, speaker_order)
            except Exception as exc:
                self.frame.after(0, lambda msg=str(exc): self._on_analysis_error(msg))
                return
            self.frame.after(0, lambda: self._on_analysis_done(result))

        threading.Thread(target=worker, daemon=True).start()

    def _show_analyzing(self) -> None:
        # §빈/로딩/에러: "화면 전체를 대체 — 다른 요소는 렌더하지 않음".
        self._clear_body()
        p = theme.PALETTE
        wrap = tk.Frame(self._body, bg=p["bg"])
        wrap.pack(expand=True, fill=tk.BOTH, pady=80)
        bar = ttk.Progressbar(wrap, mode="indeterminate", length=220)
        bar.pack()
        bar.start(12)
        tk.Label(wrap, text=t("import.analyzing", "Analyzing…"), font=theme.font(10),
                 bg=p["bg"], fg=p["text_muted"]).pack(pady=(10, 0))

    def _on_analysis_error(self, message: str) -> None:
        self._render_form()
        self._error_text = message
        self._error_label.config(text=message)
        self._error_label.pack(fill=tk.X, padx=16, pady=(0, 8), before=self._analyze_btn)

    def _on_analysis_done(self, result: dict) -> None:
        if "error" in result:
            self._on_analysis_error(result["error"])
            return
        self._text_value = ""  # a completed import starts the next one fresh
        self._render_form()
        self._open_feedback(result["session_id"], result["analysis"])

    def _open_feedback(self, session_id: int, analysis: dict) -> None:
        from app.db import queries
        from app.ui.feedback_window import FeedbackWindow
        session = queries.get_session(session_id) or {}

        def _on_close():
            if self._on_feedback_close:
                self._on_feedback_close()

        FeedbackWindow(self.frame, session=session, analysis=analysis,
                       on_close=_on_close)
