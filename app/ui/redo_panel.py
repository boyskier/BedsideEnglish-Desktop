"""LOG-06 screen — the two panels that consume the Redo/Transfer engines.

`SpokenRedoPanel` sits under the feedback window's corrections; `TransferDrillPanel`
sits in the My Mistakes review. Ported from Android `ui/screens/FeedbackScreen.kt`
(`SpokenRedoPanel`) and the transfer half of `ui/screens/SrsScreen.kt`.

Both are thin: they lay out what :mod:`app.analysis.redo_transfer` selected and
route the verdict through :mod:`app.analysis.redo_session`. The judging widget
itself is :class:`app.ui.speaking_attempt_panel.SpeakingAttemptPanel`.
"""
from __future__ import annotations

import threading
import tkinter as tk
from tkinter import ttk
from typing import Callable, Optional, Sequence

from app.analysis import redo_session, redo_transfer
from app.analysis.speaking_judge import SpeakingJudgment
from app.db import queries

_PANEL_BG = "#eef2ff"
_CARD_BG = "#ffffff"


def gemini_judge_available() -> bool:
    from app import api_keys
    return bool(api_keys.active_key("gemini"))


def _gemini() -> tuple[str, str, str]:
    """(key, model, l1) for the spoken judges."""
    from app import api_keys
    from app.api.gemini_service import DEFAULT_GEMINI_ANALYSIS_MODEL
    return (
        api_keys.active_key("gemini"),
        DEFAULT_GEMINI_ANALYSIS_MODEL,
        queries.get_setting("native_language", "ko"),
    )


def redo_judge(target: redo_transfer.RedoTarget) -> Optional[Callable[[bytes], Optional[SpeakingJudgment]]]:
    """A judge bound to one redo target, or ``None`` with no key.

    ``None`` is a real mode: the panel then asks the learner to grade themselves,
    exactly like the SRS flashcard it replaces.
    """
    key, model, l1 = _gemini()
    if not key:
        return None

    def judge(pcm: bytes) -> Optional[SpeakingJudgment]:
        from app.analysis import speaking_judge
        return speaking_judge.judge_redo(
            key, model, pcm,
            target_text=target.corrected,
            original_text=target.original,
            l1_lang=l1,
            focus_hint=target.explanation,
        )

    return judge


def transfer_judge(
    prompt: redo_transfer.TransferPrompt,
    original: str,
) -> Optional[Callable[[bytes], Optional[SpeakingJudgment]]]:
    key, model, l1 = _gemini()
    if not key:
        return None

    def judge(pcm: bytes) -> Optional[SpeakingJudgment]:
        from app.analysis import speaking_judge
        return speaking_judge.judge_transfer(
            key, model, pcm,
            scenario=prompt.scenario,
            target_text=prompt.target_phrase,
            original_text=original,
            l1_lang=l1,
        )

    return judge


def speak(text: str) -> None:
    """Read the model phrase aloud on a worker thread. Best effort."""
    def worker() -> None:
        try:
            from app.analysis.shadowing_engine import synthesize_tts
            from app.voice.attempt_recorder import play_attempt_pcm
            result = synthesize_tts(text)
            if not result:
                return
            pcm, rate = result
            if pcm:
                play_attempt_pcm(pcm, rate)
        except Exception:
            pass

    threading.Thread(target=worker, daemon=True).start()


class SpokenRedoPanel(tk.Frame):
    """Say the corrected sentences out loud, while the mistake is still warm.

    Placed *after* the corrections list rather than before it, matching Android:
    the targets are derived from corrections the learner has read, and a redo
    offered before they have seen what was wrong is a phrase with no referent.

    A card disappears once it has been answered. Leaving a graded card on screen
    invites re-grading the same phrase into the SRS ladder several times, which
    would inflate the streak this panel deliberately refuses to touch.
    """

    def __init__(
        self,
        parent: tk.Misc,
        targets: Sequence[redo_transfer.RedoTarget],
        on_result: Optional[Callable[[redo_transfer.RedoTarget, bool], None]] = None,
    ) -> None:
        super().__init__(parent, bg=_PANEL_BG, highlightbackground="#c7d2fe",
                         highlightthickness=1)
        self._targets = list(targets)
        self._on_result = on_result or self._default_apply
        self._done: set[int] = set()
        self._build()

    @staticmethod
    def _default_apply(target: redo_transfer.RedoTarget, passed: bool) -> None:
        try:
            redo_session.apply_redo_result(target, passed)
        except Exception:
            # SRS credit is best-effort; never break the feedback window over it.
            pass

    def _build(self) -> None:
        header = tk.Frame(self, bg=_PANEL_BG)
        header.pack(fill=tk.X, padx=10, pady=(8, 0))
        tk.Label(header, text="🎤 Say it again", bg=_PANEL_BG, fg="#3730a3",
                 font=("Segoe UI", 10, "bold")).pack(side=tk.LEFT)
        self._counter = tk.Label(header, text=f"0/{len(self._targets)}", bg=_PANEL_BG,
                                 fg="#4338ca", font=("Segoe UI", 9, "bold"))
        self._counter.pack(side=tk.RIGHT)

        tk.Label(self, text=("Reading a correction is recognition. Saying it is the "
                             "skill you need on the ward."),
                 bg=_PANEL_BG, fg="#4b5563", font=("Segoe UI", 8),
                 wraplength=600, justify=tk.LEFT).pack(anchor="w", padx=10, pady=(2, 6))

        self._cards: list[tk.Frame] = []
        for index, target in enumerate(self._targets):
            self._cards.append(self._build_card(index, target))

    def _build_card(self, index: int, target: redo_transfer.RedoTarget) -> tk.Frame:
        card = tk.Frame(self, bg=_CARD_BG, highlightbackground="#e5e7eb",
                        highlightthickness=1)
        card.pack(fill=tk.X, padx=10, pady=(0, 8))

        tk.Label(card, text=f"#{index + 1} · {target.category or 'correction'}",
                 bg=_CARD_BG, fg="#6b7280",
                 font=("Segoe UI", 8)).pack(anchor="w", padx=8, pady=(6, 2))
        tk.Label(card, text=target.original, bg=_CARD_BG, fg="#dc2626",
                 font=("Segoe UI", 9, "overstrike"), wraplength=560,
                 justify=tk.LEFT).pack(anchor="w", padx=8)
        tk.Label(card, text=target.corrected, bg=_CARD_BG, fg="#16a34a",
                 font=("Segoe UI", 10, "bold"), wraplength=560,
                 justify=tk.LEFT).pack(anchor="w", padx=8, pady=(0, 4))

        from app.ui.speaking_attempt_panel import SpeakingAttemptPanel
        judge = redo_judge(target)
        verdict_box: dict[str, SpeakingJudgment] = {}
        attempt = SpeakingAttemptPanel(
            card,
            target_text=target.corrected,
            judge=judge,
            on_verdict=lambda v: (verdict_box.__setitem__("v", v),
                                  apply_row.pack(fill=tk.X, padx=8, pady=(0, 8))),
            on_speak_target=lambda text=target.corrected: speak(text),
            bg=_CARD_BG,
        )
        attempt.pack(fill=tk.X, padx=8, pady=(0, 4))

        apply_row = tk.Frame(card, bg=_CARD_BG)
        if judge is None:
            # No AI judge: the learner grades their own attempt, exactly like the
            # SRS flashcard fallback this panel replaces.
            apply_row.pack(fill=tk.X, padx=8, pady=(0, 8))
            ttk.Button(apply_row, text="Still learning",
                       command=lambda: self._answer(index, target, False)).pack(side=tk.LEFT)
            ttk.Button(apply_row, text="Got it",
                       command=lambda: self._answer(index, target, True)).pack(side=tk.LEFT, padx=6)
        else:
            ttk.Button(
                apply_row, text="Apply this result",
                command=lambda: self._answer(
                    index, target, bool(verdict_box.get("v") and verdict_box["v"].pass_)),
            ).pack(side=tk.LEFT)
        return card

    def _answer(self, index: int, target: redo_transfer.RedoTarget, passed: bool) -> None:
        if index in self._done:
            return
        self._done.add(index)
        try:
            self._on_result(target, passed)
        finally:
            self._counter.config(text=f"{len(self._done)}/{len(self._targets)}")
            card = self._cards[index]
            for child in card.winfo_children():
                child.destroy()
            mark = "✓ Said it" if passed else "↻ Keep practising"
            tk.Label(card, text=f"{mark} — {target.corrected}", bg=_CARD_BG,
                     fg="#16a34a" if passed else "#b45309",
                     font=("Segoe UI", 9, "bold"), wraplength=560,
                     justify=tk.LEFT).pack(anchor="w", padx=8, pady=6)


class TransferDrillPanel(tk.Frame):
    """Use the corrected form in a situation the learner has not seen before.

    The distinction from Redo is the point of the whole item: repeating a fixed
    sentence proves it was encoded, and only producing it in a fresh situation
    proves it can be retrieved. The situation rotates with the item's
    ``seen_count``, so a mistake met three times is met in three places.
    """

    def __init__(
        self,
        parent: tk.Misc,
        item: dict,
        domain: str = "clinical",
        on_result: Optional[Callable[[bool], None]] = None,
    ) -> None:
        super().__init__(parent, bg=_PANEL_BG, highlightbackground="#c7d2fe",
                         highlightthickness=1)
        self._item = item
        self._prompt = redo_session.transfer_prompt_for(item, domain=domain)
        self._on_result = on_result
        self._answered = False
        self._build()

    def _build(self) -> None:
        tk.Label(self, text="🔁 Use it somewhere new", bg=_PANEL_BG, fg="#3730a3",
                 font=("Segoe UI", 10, "bold")).pack(anchor="w", padx=10, pady=(8, 2))
        tk.Label(self, text=self._prompt.scenario, bg=_PANEL_BG, fg="#1f2937",
                 font=("Segoe UI", 9), wraplength=560,
                 justify=tk.LEFT).pack(anchor="w", padx=10, pady=(0, 4))
        tk.Label(self, text=self._prompt.instruction, bg=_PANEL_BG, fg="#4b5563",
                 font=("Segoe UI", 8), wraplength=560,
                 justify=tk.LEFT).pack(anchor="w", padx=10, pady=(0, 6))

        from app.ui.speaking_attempt_panel import SpeakingAttemptPanel
        original = str(self._item.get("original") or "")
        judge = transfer_judge(self._prompt, original)
        verdict_box: dict[str, SpeakingJudgment] = {}
        attempt = SpeakingAttemptPanel(
            self,
            target_text=self._prompt.target_phrase,
            judge=judge,
            on_verdict=lambda v: (verdict_box.__setitem__("v", v),
                                  self._apply_row.pack(fill=tk.X, padx=10, pady=(0, 8))),
            on_speak_target=lambda: speak(self._prompt.target_phrase),
            bg=_PANEL_BG,
        )
        attempt.pack(fill=tk.X, padx=10, pady=(0, 4))

        self._apply_row = tk.Frame(self, bg=_PANEL_BG)
        if judge is None:
            self._apply_row.pack(fill=tk.X, padx=10, pady=(0, 8))
            ttk.Button(self._apply_row, text="Still learning",
                       command=lambda: self._answer(False)).pack(side=tk.LEFT)
            ttk.Button(self._apply_row, text="Got it",
                       command=lambda: self._answer(True)).pack(side=tk.LEFT, padx=6)
        else:
            ttk.Button(
                self._apply_row, text="Apply this result",
                command=lambda: self._answer(
                    bool(verdict_box.get("v") and verdict_box["v"].pass_)),
            ).pack(side=tk.LEFT)

    def _answer(self, passed: bool) -> None:
        if self._answered:
            return
        self._answered = True
        key = self._item.get("key")
        if key:
            try:
                # Transfer is spaced retrieval in a new context, so unlike Redo it
                # does count toward mastery — that is exactly what mastery means.
                queries.update_error_item_review(key, passed)
                redo_session.record_pronunciation_attempt(
                    str(self._item.get("category") or ""),
                    str(self._item.get("corrected") or ""),
                    passed,
                )
            except Exception:
                pass
        if self._on_result is not None:
            self._on_result(passed)


__all__ = [
    "SpokenRedoPanel",
    "TransferDrillPanel",
    "gemini_judge_available",
    "redo_judge",
    "speak",
    "transfer_judge",
]
