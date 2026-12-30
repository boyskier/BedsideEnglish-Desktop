"""UI-02 in-session wiring for Open Book (LOG-01 ``OpenBookEngine``).

Mixed into :class:`app.ui.encounter_tab.EncounterTab` alongside
:class:`app.ui.session_base.SessionBase`, the same shape as
``PhrasebookSessionMixin`` (UI-03) sits on Survival/Lounge. Open Book only
supports the "encounter" mode (``open_book_engine.is_supported_mode``), so
every method here is a no-op outside it.

Two things make this mixin larger than the phrasebook one:

1. A **pre-visit gate** (``_maybe_resolve_open_book_briefing``, called from
   ``SessionBase._on_start`` before the microphone opens) — the learner can
   choose to review the case notes before a live encounter, and the choice
   must be resolved before voice starts (§핵심 판단 / §진입점 ``OpenBookBriefingDialog``).
2. **Microphone policy** — the sheet can hold the mic muted while the learner
   is reading rather than speaking (``OpenBookMicPolicy``), sharing the same
   ``self._user_muted`` flag the manual mute button uses, so this mixin must
   never fight a mute the learner set for their own reason
   (``open_book_engine.should_leave_mic_unmanaged``).
"""
from __future__ import annotations

import json
import re
import tkinter as tk
from tkinter import ttk
from typing import Optional

from app.analysis import coverage_engine
from app.analysis import open_book_engine as obe
from app.analysis.open_book import OpenBookMicPolicy
from app.db import queries
from app.ui import open_book_widgets as obw

_SLUG_RE = re.compile(r"[^a-z0-9]+")


def _specialty_key(system: str) -> str:
    slug = _SLUG_RE.sub("_", system.lower()).strip("_")
    return f"open_book_level::{slug}"


class OpenBookSessionMixin:
    _ob_frame: Optional[tk.Frame] = None
    _ob_card = None
    _ob_rules: tuple = ()
    _ob_sheet: Optional[obw.OpenBookSheet] = None
    _ob_chip: Optional[obw.OpenBookChip] = None
    _ob_phrases_chip: Optional[obw.OpenBookPhrasesChip] = None
    _ob_hud: Optional[obw.OpenBookHudStrip] = None
    _ob_level = obe.OpenBookLevel.HIDDEN
    _ob_closing_level = obe.ClosingLevel.HIDDEN
    _ob_briefed: bool = False
    _ob_previous_level: Optional[int] = None
    _ob_mic_held: bool = False
    _ob_mic_unmanaged: bool = False
    _ob_hud_dismissed: bool = False
    _ob_ever_opened: bool = False

    # ── pre-visit gate — called from SessionBase._on_start before voice starts

    def _maybe_resolve_open_book_briefing(self) -> bool:
        self._ob_level = obe.OpenBookLevel.HIDDEN
        self._ob_closing_level = obe.ClosingLevel.HIDDEN
        self._ob_briefed = False
        self._ob_mic_held = False
        self._ob_mic_unmanaged = False
        self._ob_hud_dismissed = False
        self._ob_ever_opened = False
        if not obe.is_supported_mode(getattr(self, "mode", "")):
            return True
        case_json = json.dumps(self.current_case or {})
        card = obe.card_for(case_json)
        if not obe.should_gate_briefing(
            card_available=card is not None,
            already_briefed=False,
            has_seed_transcript=False,
            uses_live_microphone=self._open_book_mic_available(),
        ):
            return True
        self._ob_briefed = obw.OpenBookBriefingDialog(self.parent_frame, card).show()
        return True

    def _open_book_mic_available(self) -> bool:
        return not self.dev_mode and not getattr(self, "_typed_demo", False)

    # ── running: build the card once per session ────────────────────────────

    def _setup_open_book(self) -> None:
        """Call from ``_after_opening_scaffold_resolved`` — the case snapshot
        is final and the mic is already live at that point (session_base.py)."""
        self._clear_open_book_frame()
        self._clear_open_book_hud()
        if not obe.is_supported_mode(getattr(self, "mode", "")):
            self._ob_card = None
            self._ob_rules = ()
            self._ob_briefed = False
            if self._ob_chip is not None:
                self._ob_chip.pack_forget()
            if self._ob_phrases_chip is not None:
                self._ob_phrases_chip.pack_forget()
            return
        case_json = json.dumps(self.current_case or {})
        card = obe.card_for(case_json)
        self._ob_card = card
        self._ob_rules = obe.rules_for(card) if card is not None else []
        self._ob_briefed = bool(self._ob_briefed) and card is not None
        if self._ob_briefed and isinstance(self.current_case, dict):
            self.current_case.setdefault("practice_aids", {})["briefed"] = True

        self._ob_previous_level = None
        system = str((self.current_case or {}).get("system") or "")
        if card is not None and system:
            prev = int(queries.get_setting(_specialty_key(system), "0") or 0)
            if prev > 0:
                self._ob_previous_level = prev

        if self._ob_chip is None:
            return
        enabled_pref = queries.get_setting("open_book_enabled", "true") == "true"
        if card is None or not (enabled_pref or self._ob_briefed):
            self._ob_chip.pack_forget()
            if self._ob_phrases_chip is not None:
                self._ob_phrases_chip.pack_forget()
            return
        self._ob_chip.pack(side=tk.LEFT, padx=4)
        self._ob_chip.set_state(self._ob_level, self._ob_briefed)
        has_sample = any(a.say for a in card.must_ask)
        if self._ob_briefed and has_sample and self._ob_phrases_chip is not None:
            self._ob_phrases_chip.pack(side=tk.LEFT, padx=4)
        elif self._ob_phrases_chip is not None:
            self._ob_phrases_chip.pack_forget()

    # ── control-row entry points ─────────────────────────────────────────────

    def _add_open_book_chip(self, ctrl_frame: tk.Frame) -> None:
        self._ob_chip = obw.OpenBookChip(ctrl_frame, on_click=self._open_open_book_sheet)
        self._ob_phrases_chip = obw.OpenBookPhrasesChip(
            ctrl_frame, on_click=lambda: self._open_open_book_sheet(initial_phrases=True))
        # Packed only once a supported, eligible session is live — see _setup_open_book.

    # ── sheet lifecycle ───────────────────────────────────────────────────────

    def _open_open_book_sheet(self, initial_phrases: bool = False) -> None:
        if self._ob_card is None:
            return
        if self._ob_sheet is not None:
            self._ob_sheet.set_showing_phrases(initial_phrases)
            return
        self._clear_open_book_hud()
        # Preserve a manual mute regardless of which entry point opened the
        # sheet (chip or the pinned HUD strip) — §OpenBookEngine.shouldLeaveMicUnmanaged.
        if obe.should_leave_mic_unmanaged(getattr(self, "_user_muted", False), self._ob_mic_held):
            self._ob_mic_unmanaged = True
        frame = self._ensure_open_book_frame()
        sheet = obw.OpenBookSheet(
            frame, self._ob_card,
            level=self._ob_level, closing_level=self._ob_closing_level,
            coverage=self._open_book_evidence(), previous_level=self._ob_previous_level,
            mic_held=self._ob_mic_held, mic_available=self._open_book_mic_available(),
            briefed=self._ob_briefed,
            on_reveal=self._on_open_book_reveal,
            on_reveal_closing=self._on_open_book_reveal_closing,
            on_release_mic=self._on_open_book_release_mic,
            on_listen=obw.speak_phrase,
            on_use_phrase=self._use_open_book_phrase,
            on_dismiss=self._close_open_book_sheet,
            initial_phrases=initial_phrases,
        )
        sheet.pack(fill=tk.BOTH, expand=True)
        self._ob_sheet = sheet
        self._ob_ever_opened = True
        self._ob_hud_dismissed = False
        self._apply_open_book_mic_policy()

    def _close_open_book_sheet(self) -> None:
        self._clear_open_book_frame()
        self._render_open_book_hud()

    def _use_open_book_phrase(self, phrase: str) -> None:
        # Voice sessions are spoken, not typed — only the keyless typed Demo
        # has a text entry to fill (mirrors Phrasebook's on_use).
        entry_var = getattr(self, "_demo_input_var", None)
        if entry_var is not None:
            entry_var.set(phrase)

    # ── reveal actions ────────────────────────────────────────────────────────

    def _on_open_book_reveal(self, level: obe.OpenBookLevel) -> None:
        if level.step <= self._ob_level.step:
            return
        self._ob_level = level
        self._record_learning_event("open_book_reveal", level=level.step, name=level.name)
        aids = self.current_case.setdefault("practice_aids", {})
        aids["open_book"] = True
        aids["sections_revealed"] = level.step
        system = str((self.current_case or {}).get("system") or "")
        if system:
            key = _specialty_key(system)
            previous = int(queries.get_setting(key, "0") or 0)
            remembered = obe.remembered_level_after_reveal(previous, level.step)
            queries.set_setting(key, str(remembered))
        if self._ob_chip is not None:
            self._ob_chip.set_state(level, self._ob_briefed)
        if self._ob_sheet is not None:
            self._ob_sheet.set_level(level)
        self._apply_open_book_mic_policy()

    def _on_open_book_reveal_closing(self, level: obe.ClosingLevel) -> None:
        if level.step <= self._ob_closing_level.step:
            return
        self._ob_closing_level = level
        self._record_learning_event("open_book_closing_reveal", level=level.step, name=level.name)
        aids = self.current_case.setdefault("practice_aids", {})
        aids["open_book"] = True
        aids["closing_revealed"] = level.step
        if self._ob_sheet is not None:
            self._ob_sheet.set_closing_level(level)
        self._apply_open_book_mic_policy()

    def _on_open_book_release_mic(self) -> None:
        self._user_muted = False
        self._ob_mic_held = False
        self._ob_mic_unmanaged = True
        self._refresh_turn_badge()
        if self._ob_sheet is not None:
            self._ob_sheet.set_mic_held(False)

    # ── mic policy — shares self._user_muted with the manual mute button ────

    def _apply_open_book_mic_policy(self) -> None:
        if self._ob_mic_unmanaged or not self._open_book_mic_available():
            return
        policy = OpenBookMicPolicy.of(queries.get_setting("open_book_mic_policy"))
        # Judge the hold on what the sheet shows: a briefed visit already reads
        # at checklist level, so its learner must not be muted while reading aloud.
        shown_level = obe.displayed_level(self._ob_level, bool(self._ob_briefed))
        should_hold = obe.should_hold_mic(policy, shown_level, self._ob_closing_level)
        if should_hold:
            if not getattr(self, "_user_muted", False):
                self._user_muted = True
                self._ob_mic_held = True
                self._refresh_turn_badge()
        elif self._ob_mic_held:
            self._user_muted = False
            self._ob_mic_held = False
            self._refresh_turn_badge()
        if self._ob_sheet is not None:
            self._ob_sheet.set_mic_held(self._ob_mic_held)

    # ── live tick — call from _on_user_turn / _on_patient_turn ──────────────

    def _open_book_evidence(self) -> dict:
        if not self._ob_rules or self._ob_card is None:
            return {}
        return coverage_engine.evaluate(self._ob_rules, self._tracker, self._transcript)

    def refresh_open_book_usage(self) -> None:
        if not self._ob_rules or self._ob_card is None:
            return
        evidence = self._open_book_evidence()
        if self._ob_sheet is not None:
            self._ob_sheet.set_coverage(evidence)
        self._render_open_book_hud()

    # ── HUD strip — pinned once the sheet has been opened at least once ─────

    def _render_open_book_hud(self) -> None:
        show = (
            self._ob_ever_opened and not self._ob_hud_dismissed
            and self._ob_sheet is None and self._ob_card is not None
        )
        if not show:
            self._clear_open_book_hud()
            return
        evidence = self._open_book_evidence()
        container = self._ensure_open_book_hud_frame()
        for child in container.winfo_children():
            child.destroy()
        hud = obw.OpenBookHudStrip(
            container, self._ob_card, evidence, self._ob_closing_level,
            on_open=self._open_open_book_sheet, on_unpin=self._unpin_open_book_hud,
        )
        hud.pack(fill=tk.X)
        self._ob_hud = hud

    def _unpin_open_book_hud(self) -> None:
        self._ob_hud_dismissed = True
        self._clear_open_book_hud()

    def _ensure_open_book_hud_frame(self) -> tk.Frame:
        if getattr(self, "_ob_hud_container", None) is None:
            self._ob_hud_container = tk.Frame(self._session_container)
        container = self._ob_hud_container
        if not container.winfo_manager():
            container.pack(side=tk.BOTTOM, fill=tk.X, before=self._ctrl_frame, padx=6, pady=(0, 2))
        return container

    def _clear_open_book_hud(self) -> None:
        self._ob_hud = None
        container = getattr(self, "_ob_hud_container", None)
        if container is None:
            return
        for child in container.winfo_children():
            child.destroy()
        if container.winfo_manager():
            container.pack_forget()

    # ── sheet's own frame, inside the right aids column ─────────────────────

    def _ensure_open_book_frame(self) -> tk.Frame:
        if self._ob_frame is None:
            self._ob_frame = tk.Frame(self._right_aids_paned)
        right = self._right_aids_paned
        if str(self._ob_frame) not in set(right.panes()):
            right.add(self._ob_frame, weight=1)
        aids_paned = self._aids_paned
        if str(right) not in set(aids_paned.panes()):
            aids_paned.add(right, weight=1)
        return self._ob_frame

    def _clear_open_book_frame(self) -> None:
        self._ob_sheet = None
        if self._ob_frame is None:
            return
        for child in self._ob_frame.winfo_children():
            child.destroy()
        right = self._right_aids_paned
        if str(self._ob_frame) in set(right.panes()):
            right.forget(self._ob_frame)
        # Only drop the shared right column if nothing else (chart/guided
        # script) is still using it — those panels manage their own
        # membership independently in _refresh_aid_panels.
        if not right.panes():
            aids_paned = self._aids_paned
            if str(right) in set(aids_paned.panes()):
                aids_paned.forget(right)

    # ── teardown ──────────────────────────────────────────────────────────────

    def _on_stop_open_book(self) -> None:
        self._clear_open_book_frame()
        self._clear_open_book_hud()
        self._ob_card = None
        self._ob_rules = ()
        self._ob_briefed = False
        self._ob_level = obe.OpenBookLevel.HIDDEN
        self._ob_closing_level = obe.ClosingLevel.HIDDEN
        self._ob_mic_held = False
        self._ob_mic_unmanaged = False
        self._ob_ever_opened = False
        if self._ob_chip is not None:
            self._ob_chip.pack_forget()
        if self._ob_phrases_chip is not None:
            self._ob_phrases_chip.pack_forget()
