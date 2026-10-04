"""Listening Lab: exact-detail recall with Gemini TTS acoustic challenges."""
from __future__ import annotations

import random
import queue
import threading
import time
import tkinter as tk
from tkinter import ttk, messagebox

from app.i18n import t
from app.db.queries import get_setting, set_setting
from app.db.listening_queries import (
    list_listening_attempts,
    record_listening_attempt,
    update_listening_assistance,
    update_listening_ratings,
)
from app.analysis.listening_drill import (
    choose_adaptive_drill,
    detect_repair_strategies,
    load_listening_drills,
    progress_summary,
    score_detail_recall,
    synthesize_listening_audio,
)
from app.analysis.prompt_builder import LISTENING_ACCENTS
from app.voice import voice_catalog
from app.voice.audio_effects import NOISE_PROFILES, apply_environment, measure_pcm


def _migrated_gender_preference() -> str:
    """This lab used to ask which voice; now it asks which kind of voice.

    A learner who had picked "Leda" was expressing a preference, even if the
    setting recorded it as a name. Carry that across as the gender of the voice
    they chose rather than silently resetting them to "Any" — and only once, so
    a later deliberate choice of "Any" is not overwritten on every open.
    """
    stored = get_setting("listening_lab_narrator_gender", None)
    if stored is not None:
        return stored
    legacy = (get_setting("listening_lab_voice", "") or "").strip()
    gender = next(
        (v.gender.value for v in voice_catalog.voices_for("gemini") if v.name == legacy),
        "",
    )
    set_setting("listening_lab_narrator_gender", gender)
    return gender


class ListeningLabWindow:
    def __init__(self, parent: tk.Widget):
        self.win = tk.Toplevel(parent)
        self.win.title(t("listening_lab.title", "Listening Lab — Hear, Commit, Verify"))
        from app.ui import dialogs
        dialogs.place_window(self.win, parent, 860, 700, min_size=(760, 620))

        self._drills = load_listening_drills()
        self._current: dict | None = None
        self._clean_pcm: bytes | None = None
        self._challenge_pcm: bytes | None = None
        self._slow_pcm: bytes | None = None
        self._sample_rate = 24000
        self._audio_metadata: dict = {}
        self._accent = "us"
        self._replay_count = 0
        self._clean_replay_count = 0
        self._reveal_count = 0
        self._repairs: list[str] = []
        self._first_play_at: float | None = None
        self._attempt_id: int | None = None
        self._detail_answer_vars: dict[str, tk.StringVar] = {}
        self._loading = False
        self._playing = False
        self._closed = False
        self._ui_queue: queue.Queue = queue.Queue()

        self._build_ui()
        self.win.protocol("WM_DELETE_WINDOW", self._on_close)
        self.win.after(80, self._poll_ui_queue)
        self._refresh_progress()
        self._new_drill()

    def _build_ui(self) -> None:
        outer = tk.Frame(self.win, padx=12, pady=10)
        outer.pack(fill=tk.BOTH, expand=True)

        tk.Label(
            outer,
            text=t(
                "listening_lab.intro",
                "Listen without subtitles, commit the exact details, then verify. "
                "Replays and repair strategies are tracked—not punished.",
            ),
            font=("Segoe UI", 10, "bold"), anchor="w", justify=tk.LEFT,
            wraplength=820,
        ).pack(fill=tk.X, pady=(0, 8))

        settings = ttk.LabelFrame(outer, text=t("listening_lab.settings", "Challenge settings"))
        settings.pack(fill=tk.X, pady=(0, 8))

        tk.Label(settings, text=t("listening_lab.accent", "Accent")).grid(row=0, column=0, padx=(8, 2), pady=6)
        self._accent_labels = {t("survival.accent_random", "🎲 Random"): "random"}
        self._accent_labels.update({name: key for key, (name, _) in LISTENING_ACCENTS.items()})
        saved_accent = get_setting("listening_lab_accent", "random")
        accent_label = next((label for label, code in self._accent_labels.items() if code == saved_accent), next(iter(self._accent_labels)))
        self._accent_var = tk.StringVar(value=accent_label)
        self._accent_combo = ttk.Combobox(
            settings, textvariable=self._accent_var, state="readonly", width=18,
            values=list(self._accent_labels),
        )
        self._accent_combo.grid(row=0, column=1, padx=(0, 8), pady=6)
        self._accent_combo.bind("<<ComboboxSelected>>", lambda e: self._on_voice_choice_changed())

        tk.Label(settings, text=t("listening_lab.pace", "Pace")).grid(row=0, column=2, padx=(4, 2), pady=6)
        self._pace_labels = {
            t("listening_lab.pace_careful", "Careful"): "careful",
            t("listening_lab.pace_natural", "Natural"): "natural",
            t("listening_lab.pace_fast", "Fast"): "fast",
            t("listening_lab.pace_very_fast", "Very fast"): "very_fast",
        }
        saved_pace = get_setting("listening_lab_pace", "natural")
        self._pace_var = tk.StringVar(value=next((k for k, v in self._pace_labels.items() if v == saved_pace), list(self._pace_labels)[1]))
        ttk.Combobox(settings, textvariable=self._pace_var, state="readonly", width=12, values=list(self._pace_labels)).grid(
            row=0, column=3, padx=(0, 8), pady=6)

        tk.Label(settings, text=t("listening_lab.environment", "Environment")).grid(row=0, column=4, padx=(4, 2), pady=6)
        self._noise_labels = {
            t(f"listening_lab.noise_{key}", meta["label"]): key
            for key, meta in NOISE_PROFILES.items()
        }
        saved_noise = get_setting("listening_lab_noise", "clean")
        self._noise_var = tk.StringVar(value=next((k for k, v in self._noise_labels.items() if v == saved_noise), list(self._noise_labels)[0]))
        ttk.Combobox(settings, textvariable=self._noise_var, state="readonly", width=16, values=list(self._noise_labels)).grid(
            row=0, column=5, padx=(0, 8), pady=6)

        tk.Label(settings, text=t("listening_lab.level", "Level")).grid(row=1, column=0, padx=(8, 2), pady=(0, 6))
        self._difficulty_labels = {t("listening_lab.adaptive", "Adaptive"): "adaptive", "1": "1", "2": "2", "3": "3", "4": "4"}
        saved_level = get_setting("listening_lab_max_difficulty", "adaptive")
        self._difficulty_var = tk.StringVar(value=next((k for k, v in self._difficulty_labels.items() if v == saved_level), list(self._difficulty_labels)[0]))
        ttk.Combobox(settings, textvariable=self._difficulty_var, state="readonly", width=10, values=list(self._difficulty_labels)).grid(
            row=1, column=1, padx=(0, 8), pady=(0, 6), sticky="w")

        tk.Label(settings, text=t("listening_lab.narrator", "Narrator")).grid(row=1, column=2, padx=(4, 2), pady=(0, 6))
        self._gender_labels = {
            t("listening_lab.gender_random", "Any"): "",
            t("listening_lab.gender_female", "Female"): "female",
            t("listening_lab.gender_male", "Male"): "male",
        }
        saved_gender = _migrated_gender_preference()
        self._gender_var = tk.StringVar(value=next(
            (k for k, v in self._gender_labels.items() if v == saved_gender),
            list(self._gender_labels)[0]))
        self._narrator_combo = ttk.Combobox(
            settings, textvariable=self._gender_var, state="readonly", width=12,
            values=list(self._gender_labels))
        self._narrator_combo.grid(row=1, column=3, padx=(0, 8), pady=(0, 6), sticky="w")
        self._narrator_combo.bind("<<ComboboxSelected>>", lambda e: self._on_voice_choice_changed())
        ttk.Button(settings, text=t("listening_lab.new", "🎲 New adaptive drill"), command=self._new_drill).grid(
            row=1, column=4, columnspan=2, padx=8, pady=(0, 6), sticky="e")
        settings.columnconfigure(5, weight=1)

        self._progress_var = tk.StringVar()
        tk.Label(outer, textvariable=self._progress_var, fg="#374151", anchor="w").pack(fill=tk.X, pady=(0, 6))

        card = ttk.LabelFrame(outer, text=t("listening_lab.current", "Current real-life clip"))
        card.pack(fill=tk.X, pady=(0, 8))
        self._context_var = tk.StringVar()
        tk.Label(card, textvariable=self._context_var, font=("Segoe UI", 11, "bold"), anchor="w", wraplength=800).pack(fill=tk.X, padx=10, pady=(8, 2))
        self._meta_var = tk.StringVar()
        tk.Label(card, textvariable=self._meta_var, fg="#6b7280", anchor="w", wraplength=800).pack(fill=tk.X, padx=10, pady=(0, 8))
        self._status_var = tk.StringVar()
        tk.Label(card, textvariable=self._status_var, fg="#3730a3", anchor="w", wraplength=800).pack(fill=tk.X, padx=10, pady=(0, 8))

        actions = tk.Frame(outer)
        actions.pack(fill=tk.X, pady=(0, 8))
        self._play_btn = ttk.Button(actions, text=t("listening_lab.play", "▶ Play challenge"), command=self._toggle_play)
        self._play_btn.pack(side=tk.LEFT, padx=(0, 5))
        self._repeat_btn = ttk.Button(actions, text=t("listening_lab.repeat", "↻ Ask to repeat"), command=self._ask_repeat)
        self._repeat_btn.pack(side=tk.LEFT, padx=5)
        self._slower_btn = ttk.Button(actions, text=t("listening_lab.slower", "🐢 Ask more slowly"), command=self._ask_slower)
        self._slower_btn.pack(side=tk.LEFT, padx=5)
        self._clean_btn = ttk.Button(actions, text=t("listening_lab.clean", "🔈 Clean replay"), command=lambda: self._play(True))
        self._clean_btn.pack(side=tk.LEFT, padx=5)
        self._reveal_btn = ttk.Button(actions, text=t("listening_lab.reveal", "👁 Reveal transcript"), command=self._reveal)
        self._reveal_btn.pack(side=tk.LEFT, padx=5)
        self._reveal_btn.config(state=tk.DISABLED)

        answer_box = ttk.LabelFrame(outer, text=t("listening_lab.commit_title", "Commit what you heard"))
        answer_box.pack(fill=tk.BOTH, expand=True, pady=(0, 8))
        tk.Label(
            answer_box,
            text=t("listening_lab.answer_hint", "Type the exact names, numbers, times, prices, or directions you heard."),
            anchor="w",
        ).pack(fill=tk.X, padx=8, pady=(7, 2))
        self._detail_fields = tk.Frame(answer_box)
        self._detail_fields.pack(fill=tk.X, padx=8, pady=(2, 3))
        # Free text remains as a backwards-compatible full read-back option.
        # Per-detail fields are preferred because their labels bind people,
        # destinations, and values to the relation the learner intended.
        self._answer = tk.Text(answer_box, height=2, wrap=tk.WORD, font=("Segoe UI", 10))
        self._answer.pack(fill=tk.X, padx=8, pady=4)
        self._commit_btn = ttk.Button(
            answer_box,
            text=t("listening_lab.commit", "✓ Commit answer before revealing"),
            command=self._commit,
        )
        self._commit_btn.pack(anchor="e", padx=8, pady=(2, 8))

        self._result = tk.Text(answer_box, height=7, wrap=tk.WORD, state=tk.DISABLED, bg="#f9fafb")
        self._result.pack(fill=tk.BOTH, expand=True, padx=8, pady=(0, 8))

        ratings = tk.Frame(outer)
        ratings.pack(fill=tk.X)
        tk.Label(ratings, text=t("listening_lab.field_rating", "Optional field validation (1–5):")).pack(side=tk.LEFT)
        self._auth_var = tk.StringVar(value="")
        self._accent_rating_var = tk.StringVar(value="")
        self._natural_var = tk.StringVar(value="")
        for label, var in (
            (t("listening_lab.authenticity", "ordinary/real"), self._auth_var),
            (t("listening_lab.accent_match", "accent match"), self._accent_rating_var),
            (t("listening_lab.naturalness", "naturalness"), self._natural_var),
        ):
            tk.Label(ratings, text=label).pack(side=tk.LEFT, padx=(8, 2))
            ttk.Combobox(ratings, textvariable=var, state="readonly", width=3, values=["", "1", "2", "3", "4", "5"]).pack(side=tk.LEFT)
        ttk.Button(ratings, text=t("listening_lab.save_rating", "Save ratings"), command=self._save_ratings).pack(side=tk.RIGHT)

    def _save_settings(self) -> None:
        set_setting("listening_lab_accent", self._accent_labels.get(self._accent_var.get(), "random"))
        set_setting("listening_lab_pace", self._pace_labels.get(self._pace_var.get(), "natural"))
        set_setting("listening_lab_noise", self._noise_labels.get(self._noise_var.get(), "clean"))
        set_setting("listening_lab_narrator_gender",
                    self._gender_labels.get(self._gender_var.get(), ""))
        set_setting("listening_lab_max_difficulty", self._difficulty_labels.get(self._difficulty_var.get(), "adaptive"))

    def _refresh_progress(self) -> None:
        summary = progress_summary(list_listening_attempts())
        weakest = summary.get("weakest_tag") or "—"
        self._progress_var.set(t(
            "listening_lab.progress",
            "Progress: {correct}/{total} exact details · {first} first-pass clips · {repairs} repairs · next focus: {weak}",
            correct=summary["details_correct"], total=summary["details_total"],
            first=summary["first_pass_successes"], repairs=summary["repair_count"], weak=weakest,
        ))

    def _build_detail_answer_fields(self) -> None:
        for child in self._detail_fields.winfo_children():
            child.destroy()
        self._detail_answer_vars = {}
        for index, detail in enumerate((self._current or {}).get("details") or []):
            key = str(detail.get("key") or index)
            var = tk.StringVar()
            self._detail_answer_vars[key] = var
            # Two compact field pairs per row keep five-detail drills inside
            # the existing 700px window.
            row, pair = divmod(index, 2)
            column = pair * 2
            tk.Label(
                self._detail_fields,
                text=f"{detail.get('label') or key}:",
                anchor="e",
            ).grid(row=row, column=column, padx=(0 if pair == 0 else 12, 4), pady=2, sticky="e")
            ttk.Entry(self._detail_fields, textvariable=var, width=25).grid(
                row=row, column=column + 1, pady=2, sticky="ew",
            )
            self._detail_fields.columnconfigure(column + 1, weight=1)

    def _sync_assistance_log(self) -> None:
        if self._attempt_id is None:
            return
        update_listening_assistance(
            self._attempt_id,
            replay_count=self._replay_count,
            clean_replay_count=self._clean_replay_count,
            reveal_count=self._reveal_count,
            repair_strategies=self._repairs,
        )

    def _new_drill(self) -> None:
        if self._loading:
            return
        self._save_settings()
        attempts = list_listening_attempts()
        level = self._difficulty_labels.get(self._difficulty_var.get(), "adaptive")
        cap = None if level == "adaptive" else int(level)
        self._current = choose_adaptive_drill(self._drills, attempts, max_difficulty=cap)
        if not self._current:
            self._status_var.set(t("listening_lab.no_drills", "No listening drills are available."))
            return
        self._pick_accent(self._current)
        self._replay_count = self._clean_replay_count = self._reveal_count = 0
        self._repairs = []
        self._first_play_at = None
        self._attempt_id = None
        self._commit_btn.config(state=tk.NORMAL)
        self._reveal_btn.config(state=tk.DISABLED)
        self._answer.delete("1.0", tk.END)
        self._build_detail_answer_fields()
        self._set_result("")
        self._context_var.set(self._current.get("context", ""))
        # §진입점/§액션 — a new drill un-freezes the accent/narrator dropdowns
        # a previous commit may have locked (§핵심 판단: voice choice is
        # meaningless once the answer is already in, so it's re-enabled only
        # when there is a fresh, uncommitted drill to apply it to).
        self._set_voice_controls_locked(False)
        self._start_generation(self._current)

    def _pick_accent(self, drill: dict) -> None:
        requested_accent = self._accent_labels.get(self._accent_var.get(), "random")
        candidates = drill.get("accent_candidates") or list(LISTENING_ACCENTS)
        self._accent = random.choice(candidates) if requested_accent == "random" else requested_accent

    def _on_voice_choice_changed(self) -> None:
        """§재생 로직 — accent/voice cache is scoped to (accent, gender): a
        selection change must invalidate the cached clip and re-synthesize
        the SAME drill, not roll a new one. Locked out entirely once
        committed (§액션 — re-voicing a graded answer is meaningless)."""
        if self._current is None or self._attempt_id is not None or self._loading:
            return
        self._pick_accent(self._current)
        self._start_generation(self._current)

    def _set_voice_controls_locked(self, locked: bool) -> None:
        state = tk.DISABLED if locked else "readonly"
        self._accent_combo.config(state=state)
        self._narrator_combo.config(state=state)

    def _start_generation(self, drill: dict) -> None:
        """Kick off (re)synthesis for ``drill`` at the current accent/pace/
        noise/voice settings. Shared by a fresh drill pick and a live accent/
        voice change on the same drill."""
        self._clean_pcm = self._challenge_pcm = self._slow_pcm = None
        self._audio_metadata = {}
        self._meta_var.set(t(
            "listening_lab.meta",
            "Level {level} · skills: {skills} · {accent} · {pace} · {noise}",
            level=drill.get("difficulty", 1),
            skills=", ".join(drill.get("receptive_tags") or []),
            accent=LISTENING_ACCENTS.get(self._accent, (self._accent, ""))[0],
            pace=self._pace_labels.get(self._pace_var.get(), "natural"),
            noise=self._noise_labels.get(self._noise_var.get(), "clean"),
        ))
        self._status_var.set(t("listening_lab.generating", "Generating exact-script Gemini TTS audio…"))
        self._loading = True
        self._set_playback_controls_enabled(False)
        self._play_btn.config(text=t("listening_lab.loading", "⏳ Loading…"))
        pace = self._pace_labels.get(self._pace_var.get(), "natural")
        voice = self._voice_for(drill)
        noise = self._noise_labels.get(self._noise_var.get(), "clean")
        threading.Thread(
            target=self._generate_worker,
            args=(dict(drill), self._accent, pace, voice, noise),
            daemon=True,
        ).start()

    def _set_playback_controls_enabled(self, enabled: bool) -> None:
        state = tk.NORMAL if enabled else tk.DISABLED
        self._play_btn.config(state=state)
        self._repeat_btn.config(state=state)
        self._slower_btn.config(state=state)
        self._clean_btn.config(state=state)

    def _gender_preference(self) -> str:
        return self._gender_labels.get(self._gender_var.get(), "")

    def _voice_for(self, drill: dict) -> str:
        """Which narrator reads this drill.

        Derived from (drill, accent, gender) rather than chosen from a list, so
        the learner meets a different narrator on different drills — variety is
        part of listening practice — while the *same* drill always sounds the
        same person, however often they replay it. The determinism is not
        cosmetic: the audio cache is keyed on the voice name, so a re-rolled
        pick would miss the cache and pay for the same clip again.
        """
        gender = self._gender_preference()
        seed = f"{drill.get('id', '')}|{self._accent}|{gender}"
        return voice_catalog.voice_for_key(
            "gemini", seed, voice_catalog.parse_gender(gender)).name

    def _generate_worker(
        self, drill: dict, accent: str, pace: str, voice: str, noise: str,
    ) -> None:
        """Generate audio without reading or mutating any Tk object."""
        try:
            pcm, rate, source_meta = synthesize_listening_audio(drill, accent, pace, voice)
            challenge = apply_environment(pcm, rate, noise, seed=drill.get("id", ""))
            metadata = {
                **source_meta,
                "clean_measurement": measure_pcm(pcm, rate),
                "challenge_measurement": measure_pcm(challenge, rate),
                "environment": noise,
            }
            self._ui_queue.put(("generation_done", (pcm, challenge, rate, metadata)))
        except Exception as exc:
            self._ui_queue.put(("generation_failed", str(exc)))

    def _generation_done(self, clean: bytes, challenge: bytes, rate: int, metadata: dict) -> None:
        self._clean_pcm, self._challenge_pcm, self._sample_rate = clean, challenge, rate
        self._audio_metadata = metadata
        self._loading = False
        self._set_playback_controls_enabled(True)
        self._update_play_button()
        self._status_var.set(t("listening_lab.ready", "Ready. Play once, then commit the details before using help."))

    def _generation_failed(self, error: str) -> None:
        self._loading = False
        self._set_playback_controls_enabled(True)
        self._update_play_button()
        self._status_var.set(t("listening_lab.generate_failed", "Audio generation failed: {error}", error=error))

    def _toggle_play(self) -> None:
        """§표시 정보 5 — Play/Stop is one toggle button, not two separate
        actions: whatever is currently playing (challenge, clean, or slow),
        a second press stops it in place."""
        if self._playing:
            self._stop_playback()
        else:
            self._play(False)

    def _update_play_button(self) -> None:
        self._play_btn.config(
            text=t("listening_lab.stop", "⏹ Stop") if self._playing
            else t("listening_lab.play", "▶ Play challenge")
        )

    def _play(self, clean: bool, count_replay: bool = True) -> None:
        pcm = self._clean_pcm if clean else self._challenge_pcm
        if not pcm:
            self._status_var.set(t("listening_lab.not_ready", "Audio is not ready yet."))
            return
        if self._playing:
            return
        if self._first_play_at is None:
            self._first_play_at = time.monotonic()
        elif count_replay:
            self._replay_count += 1
        if clean and count_replay:
            self._clean_replay_count += 1
        self._start_playback(pcm)
        self._sync_assistance_log()
        kind = (
            t("listening_lab.clean_kind", "clean")
            if clean else t("listening_lab.challenge_kind", "challenge")
        )
        self._status_var.set(t("listening_lab.playing", "Playing {kind} audio…", kind=kind))

    def _start_playback(self, pcm: bytes) -> None:
        if self._playing:
            return
        self._playing = True
        self._update_play_button()
        threading.Thread(
            target=self._play_worker,
            args=(pcm, self._sample_rate),
            daemon=True,
        ).start()

    def _stop_playback(self) -> None:
        try:
            import sounddevice as sd
            sd.stop()
        except Exception:
            pass
        self._playing = False
        self._update_play_button()
        self._status_var.set("")

    def _play_worker(self, pcm: bytes, sample_rate: int) -> None:
        """Play audio in a worker and report completion through the UI queue."""
        try:
            import numpy as np
            import sounddevice as sd
            samples = np.frombuffer(pcm, dtype=np.int16)
            sd.play(samples, samplerate=sample_rate)
            sd.wait()
            self._ui_queue.put(("play_done", None))
        except Exception as exc:
            self._ui_queue.put(("play_failed", str(exc)))

    def _ask_repeat(self) -> None:
        if self._playing:
            return
        self._repairs.append("repeat")
        self._play(False)

    def _ask_slower(self) -> None:
        if self._playing:
            return
        self._repairs.append("slow")
        if not self._clean_pcm:
            return
        if self._slow_pcm is None:
            from app.voice.speed_control import stretch_complete_pcm
            self._slow_pcm = stretch_complete_pcm(self._clean_pcm, self._sample_rate, 0.8)
        if self._first_play_at is None:
            self._first_play_at = time.monotonic()
        else:
            self._replay_count += 1
        self._clean_replay_count += 1
        self._start_playback(self._slow_pcm)
        self._sync_assistance_log()
        self._status_var.set(t(
            "listening_lab.slow_strategy",
            "Repair logged. Replaying the exact line cleanly at 0.8×.",
        ))

    def _poll_ui_queue(self) -> None:
        """Apply worker results on Tk's owning thread."""
        try:
            while True:
                kind, payload = self._ui_queue.get_nowait()
                if kind == "generation_done":
                    self._generation_done(*payload)
                elif kind == "generation_failed":
                    self._generation_failed(payload)
                elif kind == "play_done":
                    self._playing = False
                    self._update_play_button()
                elif kind == "play_failed":
                    self._playing = False
                    self._update_play_button()
                    self._status_var.set(t(
                        "listening_lab.play_failed",
                        "Playback failed: {error}",
                        error=payload,
                    ))
        except queue.Empty:
            pass
        finally:
            # Reschedule even if one result's handler raised (the error still
            # reaches the error dialog); otherwise every later result would be
            # stranded and the window would sit on "Loading…" for good.
            if not self._closed:
                self.win.after(80, self._poll_ui_queue)

    def _on_close(self) -> None:
        self._closed = True
        try:
            import sounddevice as sd
            sd.stop()
        except Exception:
            pass
        self.win.destroy()

    def _reveal(self) -> None:
        if not self._current:
            return
        if self._attempt_id is None:
            self._status_var.set(t(
                "listening_lab.answer_needed",
                "Type what you heard before checking the transcript.",
            ))
            return
        self._reveal_count = max(1, self._reveal_count)
        self._sync_assistance_log()
        self._set_result(t(
            "listening_lab.transcript_reveal", "TRANSCRIPT:\n{transcript}",
            transcript=self._current.get("transcript", ""),
        ))

    def _commit(self) -> None:
        if not self._current:
            return
        if self._attempt_id is not None:
            self._status_var.set(t(
                "listening_lab.already_committed",
                "This answer is already recorded. Choose a new drill for another attempt.",
            ))
            return
        free_text = self._answer.get("1.0", tk.END).strip()
        answer_details = {
            key: var.get().strip() for key, var in self._detail_answer_vars.items()
        }
        has_structured_answer = any(answer_details.values())
        if not free_text and not has_structured_answer:
            messagebox.showinfo(
                t("listening_lab.answer_needed_title", "Commit an answer"),
                t("listening_lab.answer_needed", "Type what you heard before checking the transcript."),
                parent=self.win,
            )
            return
        if has_structured_answer:
            answer_payload: str | dict[str, str] = dict(answer_details)
            if free_text:
                answer_payload["__free_text__"] = free_text
            labels = {
                str(item.get("key")): str(item.get("label") or item.get("key"))
                for item in self._current.get("details") or []
            }
            answer_parts = [
                f"{labels.get(key, key)}: {value}"
                for key, value in answer_details.items() if value
            ]
            if free_text:
                answer_parts.append(f"Full read-back: {free_text}")
            answer = "; ".join(answer_parts)
        else:
            answer_payload = free_text
            answer = free_text
        score = score_detail_recall(self._current, answer_payload)
        assistance_before_commit = (
            self._replay_count > 0
            or self._clean_replay_count > 0
            or bool(self._repairs)
        )
        typed_repairs = detect_repair_strategies(answer)
        repairs = list(dict.fromkeys(self._repairs + typed_repairs))
        self._repairs = repairs
        first_pass = (
            score["accuracy"] == 1.0 and not assistance_before_commit
            and not repairs
        )
        latency = time.monotonic() - self._first_play_at if self._first_play_at else None
        noise = self._noise_labels.get(self._noise_var.get(), "clean")
        pace = self._pace_labels.get(self._pace_var.get(), "natural")
        attempt = {
            "drill_id": self._current.get("id"),
            "category": self._current.get("category"),
            "difficulty": self._current.get("difficulty", 1),
            "skill_tags": self._current.get("receptive_tags") or [],
            "accent": self._accent,
            "pace": pace,
            "noise_profile": noise,
            "voice_name": self._voice_for(self._current or {}),
            "provider": "gemini_tts",
            "audio_source": self._audio_metadata.get("source"),
            "audio_metadata": self._audio_metadata,
            "answer_text": answer,
            "answer_details": answer_details if has_structured_answer else {},
            **score,
            "assistance_before_commit": assistance_before_commit,
            "unaided_details_correct": (
                None if assistance_before_commit else score["details_correct"]
            ),
            "unaided_details_total": (
                None if assistance_before_commit else score["details_total"]
            ),
            "unaided_accuracy": None if assistance_before_commit else score["accuracy"],
            "assisted_details_correct": (
                score["details_correct"] if assistance_before_commit else None
            ),
            "assisted_details_total": (
                score["details_total"] if assistance_before_commit else None
            ),
            "assisted_accuracy": score["accuracy"] if assistance_before_commit else None,
            "first_pass_correct": first_pass,
            "replay_count": self._replay_count,
            "clean_replay_count": self._clean_replay_count,
            "reveal_count": self._reveal_count,
            "repair_count": len(repairs),
            "repair_strategies": repairs,
            "response_latency_seconds": latency,
        }
        self._attempt_id = record_listening_attempt(attempt)
        self._commit_btn.config(state=tk.DISABLED)
        self._reveal_btn.config(state=tk.NORMAL)
        # §표시 정보 4 — re-voicing a graded answer is meaningless, so the
        # accent/narrator dropdowns freeze the moment there is a scored
        # attempt to preserve.
        self._set_voice_controls_locked(True)
        missed = [item["label"] for item in score["detail_results"] if not item["correct"]]
        result = t(
            "listening_lab.result",
            "Exact details: {correct}/{total} ({pct:.0f}%)\nFirst-pass complete: {first}\n"
            "Replays: {replays}; repairs: {repairs}; response: {latency}\nMissed: {missed}\n\nTRANSCRIPT:\n{transcript}",
            correct=score["details_correct"], total=score["details_total"], pct=score["accuracy"] * 100,
            first=(
                t("listening_lab.yes", "yes") if first_pass
                else t("listening_lab.no", "no")
            ),
            replays=self._replay_count,
            repairs=", ".join(repairs) or t("listening_lab.none", "none"),
            latency=f"{latency:.1f}s" if latency is not None else "—",
            missed=", ".join(missed) or t("listening_lab.none", "none"),
            transcript=self._current.get("transcript", ""),
        )
        self._set_result(result)
        # The commit result includes the transcript, so record that post-commit
        # reveal explicitly. It cannot alter the already frozen evidence phase.
        self._reveal_count = 1
        self._sync_assistance_log()
        self._refresh_progress()

    def _set_result(self, text: str) -> None:
        self._result.config(state=tk.NORMAL)
        self._result.delete("1.0", tk.END)
        self._result.insert("1.0", text)
        self._result.config(state=tk.DISABLED)

    def _save_ratings(self) -> None:
        if not self._attempt_id:
            self._status_var.set(t("listening_lab.rate_after", "Commit an attempt before saving ratings."))
            return
        values = []
        for var in (self._auth_var, self._accent_rating_var, self._natural_var):
            values.append(int(var.get()) if var.get().isdigit() else None)
        update_listening_ratings(self._attempt_id, *values)
        self._status_var.set(t("listening_lab.ratings_saved", "Validation ratings saved locally."))
