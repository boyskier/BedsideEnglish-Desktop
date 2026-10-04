"""UI-03 in-session wiring — the staged sheet/chip/live-tick/snapshot loop,
shared by SurvivalTab and LoungeTab so it is written once rather than
duplicated with two chances to drift.

Mixed in alongside :class:`app.ui.session_base.SessionBase`. Requires the
host class to provide ``self.current_case``, ``self._transcript``,
``self._left_aids_paned`` (all already on ``SessionBase``) and ``self.mode``
(each tab already sets this to its own string).
"""
from __future__ import annotations

import json
import tkinter as tk
from typing import Optional

from app.analysis import coverage_engine
from app.analysis import everyday_phrasebook as ephrase
from app.analysis.everyday_phrasebook import EverydayPhrase, PhrasebookLevel
from app.db import queries
from app.ui import phrasebook_widgets as pbw


class PhrasebookSessionMixin:
    _phrasebook_frame: Optional[tk.Frame] = None
    _phrasebook_card = None
    _phrasebook_rules: tuple = ()
    _phrasebook_sheet: Optional[pbw.PhrasebookSheet] = None
    _phrasebook_chip: Optional[pbw.PhrasebookChip] = None

    # ── idle: pre-session preview (§B3 ScenePhrasesCard) ────────────────────

    def refresh_phrasebook_preview(self) -> None:
        """Call whenever the case/scenario selection changes, before Start."""
        if getattr(self, "_running", False):
            return
        if not ephrase.is_supported_mode(getattr(self, "mode", "")):
            self._clear_phrasebook_frame()
            return
        native = queries.get_setting("native_language", "en")
        case_json = json.dumps(self.current_case or {})
        bank = ephrase.load_bank(native)
        preview = ephrase.preview(bank, case_json, native)
        if not preview:
            self._clear_phrasebook_frame()
            return
        frame = self._ensure_phrasebook_frame()
        for child in frame.winfo_children():
            child.destroy()
        pbw.ScenePhrasesCard(
            frame, preview, on_opened=self._mark_phrasebook_previewed,
        ).pack(fill=tk.X)

    def _mark_phrasebook_previewed(self) -> None:
        case_json = json.dumps(self.current_case or {})
        self.current_case = json.loads(ephrase.mark_previewed(case_json))

    # ── control-row chip ─────────────────────────────────────────────────────

    def _add_phrasebook_chip(self, ctrl_frame: tk.Frame) -> None:
        self._phrasebook_chip = pbw.PhrasebookChip(
            ctrl_frame, on_click=self._toggle_phrasebook_sheet)
        # Packed only once a supported session with offered phrases is live —
        # see _setup_phrasebook.

    # ── running: staged sheet, built once per session ───────────────────────

    def _setup_phrasebook(self) -> None:
        """Call from ``_after_opening_scaffold_resolved`` — the case is final
        and the mic is already live at that point (session_base.py)."""
        self._clear_phrasebook_frame()
        if not ephrase.is_supported_mode(getattr(self, "mode", "")):
            self._phrasebook_card = None
            self._phrasebook_rules = ()
            if self._phrasebook_chip is not None:
                self._phrasebook_chip.pack_forget()
            return
        native = queries.get_setting("native_language", "en")
        case_json = json.dumps(self.current_case or {})
        bank = ephrase.load_bank(native)
        case = self.current_case or {}
        title = case.get("patient_name") or case.get("case_name") or ""
        card = ephrase.card_for(case_json, bank, language=native, title=title)
        self._phrasebook_card = card
        self._phrasebook_rules = ephrase.rules_for(card) if card is not None else []

        if self._phrasebook_chip is None:
            return
        if card is None:
            self._phrasebook_chip.pack_forget()
            return
        self.current_case = json.loads(ephrase.with_session_snapshot(case_json, card))
        self._phrasebook_chip.pack(side=tk.LEFT, padx=4)
        self._phrasebook_chip.set_state(PhrasebookLevel.HIDDEN, 0)

    def _toggle_phrasebook_sheet(self) -> None:
        if self._phrasebook_card is None:
            return
        if self._phrasebook_sheet is not None:
            self._clear_phrasebook_frame()
            return
        frame = self._ensure_phrasebook_frame()
        title = self._phrasebook_card.title
        source = f"Everyday · {title}" if title else "Everyday"
        sheet = pbw.PhrasebookSheet(
            frame, self._phrasebook_card,
            on_use=self._use_phrasebook_phrase,
            on_level_changed=self._on_phrasebook_level_changed,
            on_close=self._toggle_phrasebook_sheet,
            source=source,
        )
        sheet.pack(fill=tk.BOTH, expand=True)
        self._phrasebook_sheet = sheet
        self._refresh_phrasebook_usage()

    def _on_phrasebook_level_changed(self, level: PhrasebookLevel) -> None:
        if self._phrasebook_chip is not None:
            self._phrasebook_chip.set_state(level, self._phrasebook_used_count())

    def _use_phrasebook_phrase(self, phrase: EverydayPhrase) -> None:
        # Voice sessions are spoken, not typed — this mirrors Open Book's
        # "Use" for its frame sentence, which likewise only targets a text
        # entry. Only the keyless typed Demo has one to fill.
        entry_var = getattr(self, "_demo_input_var", None)
        if entry_var is not None:
            entry_var.set(phrase.en)

    def _phrasebook_used_count(self) -> int:
        return self._phrasebook_sheet.used_count() if self._phrasebook_sheet else 0

    # ── live tick — call from _on_user_turn ──────────────────────────────────

    def refresh_phrasebook_usage(self) -> None:
        if not self._phrasebook_rules or self._phrasebook_card is None:
            return
        # coverage_engine.evaluate's token path only reads turns whose role is
        # "doctor" (the Android/analysis convention); session_base's live
        # transcript uses "user" for the learner's own turns, so this remaps
        # before evaluating rather than reusing the raw list.
        normalized = [
            {"role": ("doctor" if turn.get("role") == "user" else turn.get("role", "")),
             "text": turn.get("text", "")}
            for turn in self._transcript
        ]
        evidence = coverage_engine.evaluate(self._phrasebook_rules, None, normalized)
        used_ids = frozenset(
            phrase.id for phrase in self._phrasebook_card.entries
            if evidence.get(phrase.en) is not None and evidence[phrase.en].is_met
        )
        if self._phrasebook_sheet is not None:
            self._phrasebook_sheet.set_used_ids(used_ids)
        if self._phrasebook_chip is not None:
            level = self._phrasebook_sheet.level if self._phrasebook_sheet else PhrasebookLevel.HIDDEN
            self._phrasebook_chip.set_state(level, len(used_ids))
        used_en = [p.en for p in self._phrasebook_card.entries if p.id in used_ids]
        case_json = json.dumps(self.current_case or {})
        self.current_case = json.loads(ephrase.with_session_usage(case_json, used_en))

    # ── shared frame plumbing ────────────────────────────────────────────────

    def _ensure_phrasebook_frame(self) -> tk.Frame:
        if self._phrasebook_frame is None:
            self._phrasebook_frame = tk.Frame(self._left_aids_paned)
        if str(self._phrasebook_frame) not in set(self._left_aids_paned.panes()):
            self._left_aids_paned.add(self._phrasebook_frame, weight=1)
        return self._phrasebook_frame

    def _clear_phrasebook_frame(self) -> None:
        self._phrasebook_sheet = None
        if self._phrasebook_frame is None:
            return
        for child in self._phrasebook_frame.winfo_children():
            child.destroy()
        if str(self._phrasebook_frame) in set(self._left_aids_paned.panes()):
            self._left_aids_paned.forget(self._phrasebook_frame)

    def _on_stop_phrasebook(self) -> None:
        """Call from an ``_on_stop`` override — closes the sheet and clears
        per-session state so a new session starts clean."""
        self._clear_phrasebook_frame()
        self._phrasebook_card = None
        self._phrasebook_rules = ()
        if self._phrasebook_chip is not None:
            self._phrasebook_chip.pack_forget()
