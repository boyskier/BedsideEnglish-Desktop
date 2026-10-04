"""UI-04 — Say It / Listen & Repeat: listen-and-repeat drilling for high-
frequency phrase chunks, deliberately separate from patient roleplay.

Port of Android `ui/screens/ListenAndRepeatScreen.kt` + `SayItTakesUi.kt`.
The engines (`LOG-03`: `app/analysis/say_it.py`) and the phrase-bank parser
that already accepts both the desktop-era string array and the richer
object form (`app/analysis/everyday_phrasebook.py::parse_bank`, built for
UI-03/LOG-02) are reused wholesale — this module renders their output and
drives the shared `SpeakingAttemptPanel` (already the UI-01/UI-05 judging
widget).
"""
from __future__ import annotations

import tkinter as tk
from tkinter import ttk
from typing import Callable, Optional

from app.analysis import everyday_phrasebook as ephrase
from app.analysis import say_it
from app.db import queries

_SOURCE_CLINICAL = "clinical"
_SOURCE_EVERYDAY = "everyday"
_SOURCE_MINE = "mine"


def _load_categories(source: str) -> list[ephrase.EverydayPhraseCategory]:
    if source == _SOURCE_EVERYDAY:
        return ephrase.load_bank(_native_language())
    if source == _SOURCE_MINE:
        from app.analysis import my_phrasebook
        phrases = my_phrasebook.read(queries.get_setting(my_phrasebook.SETTING_KEY, "[]"))
        category = my_phrasebook.as_category(phrases)
        return [category] if category is not None else []
    # Clinical: same string/object-tolerant parser, pointed at the other bank.
    import config
    try:
        with open(config.FOUNDATIONS_PHRASES_PATH, "r", encoding="utf-8") as handle:
            return ephrase.parse_bank(handle.read(), _native_language())
    except OSError:
        return []


def _native_language() -> str:
    return queries.get_setting("native_language", "en")


class SayItWindow:
    def __init__(
        self,
        parent: tk.Misc,
        preselected_category: Optional[ephrase.EverydayPhraseCategory] = None,
    ):
        from app.i18n import t
        from app.ui import dialogs, theme
        self.top = tk.Toplevel(parent)
        self.top.title(t("say_it.window_title", "Say It"))
        dialogs.place_window(self.top, parent, 760, 640, min_size=(600, 480))
        self.top.configure(bg=theme.PALETTE["bg"])
        self._source = _SOURCE_MINE if preselected_category is not None else _SOURCE_CLINICAL
        self._category: Optional[ephrase.EverydayPhraseCategory] = None
        #: One playback slot for the whole window — Android's `SavedTakePlayer`
        #: (docs/parity/specs/UI-04.md §공유 플레이어 인스턴스).
        self._now_playing: dict = {"path": None, "button": None}
        self._body = tk.Frame(self.top, bg=theme.PALETTE["bg"])
        self._body.pack(fill=tk.BOTH, expand=True)
        # UI-03 recap "Drill these" — jump straight past the topic picker into a
        # synthetic category built from the unused phrases (never persisted).
        if preselected_category is not None:
            self._show_category(preselected_category)
        else:
            self._show_topics()

    # ── navigation ───────────────────────────────────────────────────────────

    def _show_topics(self) -> None:
        self._category = None
        for child in self._body.winfo_children():
            child.destroy()
        self._build_topics(self._body)

    def _show_category(self, category: ephrase.EverydayPhraseCategory) -> None:
        self._category = category
        for child in self._body.winfo_children():
            child.destroy()
        self._build_category(self._body, category)

    def _select_source(self, source: str) -> None:
        if source == self._source:
            return
        self._source = source
        self._show_topics()

    # ── topic list ───────────────────────────────────────────────────────────

    def _build_topics(self, parent: tk.Widget) -> None:
        from app.i18n import t
        from app.ui import theme
        p = theme.PALETTE

        header = tk.Frame(parent, bg=p["surface"])
        header.pack(fill=tk.X)
        tk.Label(header, text=t("say_it.title", "Say It"), font=("Segoe UI", 13, "bold"),
                 bg=p["surface"], fg=p["text"]).pack(anchor="w", padx=12, pady=(10, 2))
        intro_key, intro_default = (
            ("say_it.intro_everyday", "Listen, then repeat — build everyday fluency phrase by phrase.")
            if self._source == _SOURCE_EVERYDAY else
            ("say_it.intro_clinical", "Listen, then repeat — build clinical fluency phrase by phrase.")
        )
        tk.Label(header, text=t(intro_key, intro_default), font=("Segoe UI", 9), bg=p["surface"],
                 fg=p["text_muted"]).pack(anchor="w", padx=12, pady=(0, 8))

        chip_row = tk.Frame(parent, bg=p["bg"])
        chip_row.pack(fill=tk.X, padx=12, pady=(8, 4))
        for source, label in [
            (_SOURCE_CLINICAL, t("say_it.source_clinical", "Clinical")),
            (_SOURCE_EVERYDAY, t("say_it.source_everyday", "Everyday")),
            (_SOURCE_MINE, t("say_it.source_mine", "Mine")),
        ]:
            active = source == self._source
            chip = tk.Label(chip_row, text=label, font=("Segoe UI", 9, "bold" if active else "normal"),
                             bg=(p["primary_bright"] if active else p["surface_alt"]),
                             fg=(p["on_primary"] if active else p["text"]), padx=10, pady=4,
                             cursor="hand2")
            chip.pack(side=tk.LEFT, padx=(0, 6))
            chip.bind("<Button-1>", lambda _e, s=source: self._select_source(s))

        categories = _load_categories(self._source)
        if not categories:
            empty_key, empty_default = (
                ("say_it.empty_mine", "No expressions kept yet — save one from a feedback screen.")
                if self._source == _SOURCE_MINE else
                ("say_it.empty_bank", "No phrases in this bank yet.")
            )
            tk.Label(parent, text=t(empty_key, empty_default), font=("Segoe UI", 9), bg=p["bg"],
                     fg=p["text_muted"]).pack(pady=30)
            return

        canvas = tk.Canvas(parent, bg=p["bg"], highlightthickness=0)
        vsb = ttk.Scrollbar(parent, orient=tk.VERTICAL, command=canvas.yview)
        canvas.configure(yscrollcommand=vsb.set)
        vsb.pack(side=tk.RIGHT, fill=tk.Y)
        canvas.pack(fill=tk.BOTH, expand=True)
        inner = tk.Frame(canvas, bg=p["bg"])
        canvas.create_window((0, 0), window=inner, anchor="nw")
        inner.bind("<Configure>", lambda e: canvas.configure(scrollregion=canvas.bbox("all")))

        progress = say_it.read_progress(queries.get_setting(say_it.PROGRESS_SETTING_KEY, "{}"))
        for category in categories:
            self._render_topic_card(inner, category, progress)

    def _render_topic_card(self, parent: tk.Widget, category: ephrase.EverydayPhraseCategory,
                            progress: dict) -> None:
        from app.i18n import t
        from app.ui import theme
        p = theme.PALETTE
        total = len(category.phrases)
        done = 0
        in_progress = 0
        for phrase in category.phrases:
            entry = progress.get(say_it.phrase_id(category.name, phrase.en))
            if entry and entry.get("mastered"):
                done += 1
            elif entry and entry.get("attempts", 0) > 0:
                in_progress += 1

        card = tk.Frame(parent, bg=p["surface"], highlightbackground=p["border"],
                         highlightthickness=1, cursor="hand2")
        card.pack(fill=tk.X, padx=12, pady=4)
        row = tk.Frame(card, bg=p["surface"])
        row.pack(fill=tk.X, padx=10, pady=8)
        tk.Label(row, text="💬", font=("Segoe UI", 12), bg=p["surface"]).pack(side=tk.LEFT, padx=(0, 8))
        text_col = tk.Frame(row, bg=p["surface"])
        text_col.pack(side=tk.LEFT, fill=tk.X, expand=True)
        tk.Label(text_col, text=category.name, font=("Segoe UI", 10, "bold"), bg=p["surface"],
                 fg=p["text"]).pack(anchor="w")
        summary = t("say_it.topic_summary", "{n} phrases · {done}/{total} ✓",
                    n=total, done=done, total=total)
        if in_progress:
            summary += " · " + t("say_it.topic_in_progress", "{n} in progress", n=in_progress)
        tk.Label(text_col, text=summary, font=("Segoe UI", 8), bg=p["surface"],
                 fg=p["text_muted"]).pack(anchor="w")
        tk.Label(row, text="›", font=("Segoe UI", 12), bg=p["surface"], fg=p["text_muted"]).pack(
            side=tk.RIGHT)

        for widget in (card, row, text_col):
            widget.bind("<Button-1>", lambda _e, c=category: self._show_category(c))

    # ── phrase list within a topic ──────────────────────────────────────────

    def _build_category(self, parent: tk.Widget, category: ephrase.EverydayPhraseCategory) -> None:
        from app.i18n import t
        from app.ui import theme
        p = theme.PALETTE

        header = tk.Frame(parent, bg=p["surface"])
        header.pack(fill=tk.X)
        back = tk.Label(header, text="← " + t("common.back", "Back"), font=("Segoe UI", 9),
                         bg=p["surface"], fg=p["info_ink"], cursor="hand2")
        back.pack(anchor="w", padx=12, pady=(10, 2))
        back.bind("<Button-1>", lambda _e: self._show_topics())
        tk.Label(header, text=category.name, font=("Segoe UI", 12, "bold"), bg=p["surface"],
                 fg=p["text"]).pack(anchor="w", padx=12, pady=(0, 10))

        progress = say_it.read_progress(queries.get_setting(say_it.PROGRESS_SETTING_KEY, "{}"))
        takes_log = say_it.read_takes(queries.get_setting(say_it.TAKES_SETTING_KEY, "{}"))

        # Sorted once on entry, not re-sorted as verdicts arrive (spec §정렬 규칙).
        ordered = sorted(
            enumerate(category.phrases),
            key=lambda pair: (say_it.priority(progress.get(
                say_it.phrase_id(category.name, pair[1].en)), ), pair[0]),
        )

        canvas = tk.Canvas(parent, bg=p["bg"], highlightthickness=0)
        vsb = ttk.Scrollbar(parent, orient=tk.VERTICAL, command=canvas.yview)
        canvas.configure(yscrollcommand=vsb.set)
        vsb.pack(side=tk.RIGHT, fill=tk.Y)
        canvas.pack(fill=tk.BOTH, expand=True)
        inner = tk.Frame(canvas, bg=p["bg"])
        canvas.create_window((0, 0), window=inner, anchor="nw")
        inner.bind("<Configure>", lambda e: canvas.configure(scrollregion=canvas.bbox("all")))

        for _idx, phrase in ordered:
            self._render_phrase_card(inner, category, phrase, progress, takes_log)

    def _render_phrase_card(self, parent: tk.Widget, category: ephrase.EverydayPhraseCategory,
                             phrase: ephrase.EverydayPhrase, progress: dict, takes_log: dict) -> None:
        from app.i18n import t
        from app.ui import theme
        p = theme.PALETTE
        pid = say_it.phrase_id(category.name, phrase.en)
        entry = progress.get(pid)

        card = tk.Frame(parent, bg=p["surface"], highlightbackground=p["border"], highlightthickness=1)
        card.pack(fill=tk.X, padx=12, pady=4)
        tk.Label(card, text=f'"{phrase.en}"', font=("Segoe UI", 10, "bold"), bg=p["surface"],
                 fg=p["text"], wraplength=640, justify=tk.LEFT).pack(anchor="w", padx=10, pady=(8, 0))
        if phrase.function:
            tk.Label(card, text=phrase.function, font=("Segoe UI", 8), bg=p["surface"],
                     fg=p["text_muted"], wraplength=640, justify=tk.LEFT).pack(anchor="w", padx=10)

        meta_row = tk.Frame(card, bg=p["surface"])
        meta_row.pack(fill=tk.X, padx=10, pady=(2, 0))
        if phrase.register is not None:
            tk.Label(meta_row, text=phrase.register.key, font=("Segoe UI", 7), bg=p["surface_alt"],
                     fg=p["text_muted"], padx=6, pady=1).pack(side=tk.LEFT, padx=(0, 6))
        if phrase.skeleton and phrase.skeleton != phrase.en:
            tk.Label(meta_row, text=phrase.skeleton, font=("Segoe UI", 8, "italic"), bg=p["surface"],
                     fg=p["info_ink"], wraplength=500, justify=tk.LEFT).pack(side=tk.LEFT)
        if phrase.why:
            tk.Label(card, text=phrase.why, font=("Segoe UI", 8), bg=p["surface"],
                     fg=p["text_muted"], wraplength=640, justify=tk.LEFT).pack(
                anchor="w", padx=10, pady=(2, 0))

        # Progress line — 3 visually distinct states, plus an implicit 4th
        # (no line at all) for never-attempted (spec §진행 상태 3단계).
        if entry and entry.get("attempts", 0) > 0:
            self._render_progress_line(card, entry, p, t)

        attempt_area = tk.Frame(card, bg=p["surface"])
        attempt_area.pack(fill=tk.X, padx=10, pady=(4, 6))
        self._build_attempt_panel(attempt_area, category, phrase, pid)

        takes = takes_log.get(pid) or []
        if takes:
            self._render_saved_takes(card, pid, takes)

        tk.Frame(card, bg=p["surface"], height=6).pack()

    def _render_progress_line(self, parent: tk.Widget, entry: dict, p: dict, t) -> None:
        if entry.get("mastered"):
            text, color = t("say_it.progress_done", "✓ Done"), p["success"]
        elif entry.get("consecutivePasses", 0) > 0:
            text = t("say_it.progress_streak", "✓ {streak}/{goal} · one more!",
                      streak=entry["consecutivePasses"], goal=say_it.PASS_TO_MASTER)
            color = p["success"]
        else:
            focus = ", ".join(entry.get("focusWords") or [])
            text = t("say_it.progress_retry", "↻ Try again" + ("  ·  {focus}" if focus else ""),
                      focus=focus)
            color = p["accent_hover"]
        tk.Label(parent, text=text, font=("Segoe UI", 8, "bold"), bg=p["surface"], fg=color).pack(
            anchor="w", padx=10, pady=(2, 0))

    def _build_attempt_panel(self, parent: tk.Widget, category: ephrase.EverydayPhraseCategory,
                              phrase: ephrase.EverydayPhrase, pid: str) -> None:
        from app.ui.speaking_attempt_panel import SpeakingAttemptPanel
        from app.ui.redo_panel import speak, redo_judge
        from app.analysis import redo_transfer

        target = redo_transfer.RedoTarget(original="", corrected=phrase.en, explanation=phrase.why or "")
        judge = redo_judge(target)

        def on_attempt_recorded(pcm: bytes) -> None:
            # Saved unconditionally, untagged — a learner with no judge
            # configured still gets a keepsake take (spec §판정기 없음:
            # "녹음은 여전히 가능"). A verdict, if one arrives, tags this same
            # take afterward via `say_it.tag_latest` rather than needing the
            # outcome at save time.
            self._save_take(pid, pcm)

        def on_verdict(verdict) -> None:
            self._tag_latest_take(pid, getattr(verdict, "outcome", None))
            self._apply_verdict_progress(pid, verdict)

        SpeakingAttemptPanel(
            parent, target_text=phrase.en, judge=judge, on_verdict=on_verdict,
            on_speak_target=lambda: speak(phrase.en), bg=parent["bg"],
            on_attempt_recorded=on_attempt_recorded,
        ).pack(fill=tk.X)

    def _apply_verdict_progress(self, pid: str, verdict) -> None:
        """`recordSayItVerdict`'s progress half — folds the AI judgment into
        the phrase's SRS-like memory, then re-renders this topic so the
        (unsorted-until-reentry) card reflects the new state."""
        from app.analysis import intelligibility_assessment as ia
        outcome = getattr(verdict, "outcome", None) or ia.COULD_NOT_ASSESS
        progress = say_it.read_progress(queries.get_setting(say_it.PROGRESS_SETTING_KEY, "{}"))
        updated = say_it.record_attempt(
            progress.get(pid), outcome, focus_words=getattr(verdict, "uncertain_words", None))
        if updated is not None:
            progress[pid] = updated
            queries.set_setting(say_it.PROGRESS_SETTING_KEY, say_it.write_progress(progress))
        if self._category is not None:
            self._show_category(self._category)

    def _save_take(self, pid: str, pcm: bytes) -> None:
        import time
        from app.voice import learner_audio_store
        saved = learner_audio_store.save_drill_take(pid, pcm)
        if saved is None:
            return
        takes_log = say_it.read_takes(queries.get_setting(say_it.TAKES_SETTING_KEY, "{}"))
        result = say_it.add_take(takes_log, pid, {
            "path": saved["relativePath"], "durationMs": saved["durationMs"],
            "recordedAt": time.time_ns() // 1_000_000, "outcome": "",
        })
        for evicted in result["evicted"]:
            learner_audio_store.delete_clip(evicted["path"])
        queries.set_setting(say_it.TAKES_SETTING_KEY, say_it.write_takes(result["log"]))
        if self._category is not None:
            self._show_category(self._category)

    def _tag_latest_take(self, pid: str, outcome: Optional[str]) -> None:
        if not outcome:
            return
        takes_log = say_it.read_takes(queries.get_setting(say_it.TAKES_SETTING_KEY, "{}"))
        updated = say_it.tag_latest(takes_log, pid, outcome)
        queries.set_setting(say_it.TAKES_SETTING_KEY, say_it.write_takes(updated))

    def _render_saved_takes(self, parent: tk.Widget, pid: str, takes: list[dict]) -> None:
        from app.i18n import t
        from app.ui import theme
        p = theme.PALETTE
        section = tk.Frame(parent, bg=p["surface_alt"])
        section.pack(fill=tk.X, padx=10, pady=(0, 4))
        tk.Label(section, text=t("say_it.saved_takes", "Saved recordings ({n})", n=len(takes)),
                 font=("Segoe UI", 8, "bold"), bg=p["surface_alt"], fg=p["text_muted"]).pack(
            anchor="w", padx=6, pady=(4, 2))
        for take in takes:
            self._render_take_row(section, pid, take)

    def _render_take_row(self, parent: tk.Widget, pid: str, take: dict) -> None:
        from app.ui import theme
        p = theme.PALETTE
        row = tk.Frame(parent, bg=p["surface_alt"])
        row.pack(fill=tk.X, padx=6, pady=1)
        btn = tk.Button(row, text="▶", width=2, command=lambda: self._toggle_take_playback(take, btn))
        btn.pack(side=tk.LEFT)
        outcome = take.get("outcome") or ""
        mark = {"COMFORTABLE": "✓", "EFFORTFUL": "~", "CRITICAL_MISMATCH": "✗"}.get(outcome, "")
        tk.Label(row, text=f"{mark} {take.get('durationMs', 0) // 1000}s", font=("Segoe UI", 8),
                 bg=p["surface_alt"], fg=p["text_muted"]).pack(side=tk.LEFT, padx=6)
        delete = tk.Label(row, text="🗑", font=("Segoe UI", 8), bg=p["surface_alt"],
                           fg=p["text_muted"], cursor="hand2")
        delete.pack(side=tk.RIGHT)
        delete.bind("<Button-1>", lambda _e: self._delete_take(pid, take))

    def _toggle_take_playback(self, take: dict, button: tk.Button) -> None:
        """One shared slot for the whole window (spec §공유 플레이어 인스턴스)
        — stops model-speech TTS first, then plays this take exclusively."""
        path = take.get("path")
        if not path:
            return
        from app.ui.redo_panel import speak as _unused  # noqa: F401 (keeps import symmetry with panel)
        try:
            from app.voice.audio_io import sounddevice_available
            import sounddevice as sd
        except Exception:
            return
        if self._now_playing["path"] == path:
            sd.stop()
            self._now_playing = {"path": None, "button": None}
            button.config(text="▶")
            return
        sd.stop()
        if self._now_playing.get("button") is not None:
            try:
                self._now_playing["button"].config(text="▶")
            except tk.TclError:
                pass
        from app.voice import learner_audio_store
        absolute = learner_audio_store.resolve(path)
        if not absolute or not sounddevice_available():
            return
        try:
            import wave
            import numpy as np
            with wave.open(absolute, "rb") as wf:
                frames = wf.readframes(wf.getnframes())
                rate = wf.getframerate()
            sd.play(np.frombuffer(frames, dtype="int16"), samplerate=rate)
        except Exception:
            return
        button.config(text="⏸")
        self._now_playing = {"path": path, "button": button}

    def _delete_take(self, pid: str, take: dict) -> None:
        from app.voice import learner_audio_store
        if self._now_playing.get("path") == take.get("path"):
            try:
                import sounddevice as sd
                sd.stop()
            except Exception:
                pass
            self._now_playing = {"path": None, "button": None}
        takes_log = say_it.read_takes(queries.get_setting(say_it.TAKES_SETTING_KEY, "{}"))
        updated = say_it.remove_take(takes_log, pid, take.get("path", ""))
        queries.set_setting(say_it.TAKES_SETTING_KEY, say_it.write_takes(updated))
        learner_audio_store.delete_clip(take.get("path", ""))
        if self._category is not None:
            self._show_category(self._category)
