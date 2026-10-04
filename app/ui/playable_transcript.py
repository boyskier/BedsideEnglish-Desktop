"""UI-12 · Playable transcript (docs/parity/specs/UI-12.md, `TranscriptAudioUi.kt`).

Renders a stored session transcript with per-turn playback of the learner's
own recorded voice — shared by the Feedback screen's Transcript tab and by
History reopening that same window. Safety-disclaimer text is filtered at
*read* time only (LOG-15) — stored data is never rewritten, and the filter
never touches learner or narrator turns, only the AI's.
"""
from __future__ import annotations

import tkinter as tk
import wave

from app.analysis.safety_disclaimer_filter import strip as strip_disclaimer
from app.i18n import t
from app.ui import theme
from app.voice import learner_audio_store

#: One shared "now playing" handle so a new tap always replaces whatever is
#: currently playing (Android reuses a single MediaPlayer instance).
_now_playing: dict = {"turn_key": None}


def _format_duration(seconds: float) -> str:
    total = max(0, round(seconds))
    return f"{total // 60}:{total % 60:02d}"


def _clip_duration(path: str) -> float | None:
    try:
        with wave.open(path, "rb") as wf:
            return wf.getnframes() / float(wf.getframerate())
    except Exception:
        return None


def _copy_to_clipboard(widget: tk.Widget, text: str) -> None:
    widget.clipboard_clear()
    widget.clipboard_append(text)


def render_playable_transcript(parent: tk.Widget, raw_transcript: list[dict]) -> None:
    """``raw_transcript`` is the parsed ``sessions.raw_transcript`` list — each
    turn dict has ``role``/``text`` and, for a learner turn with a saved clip,
    ``learner_audio_path`` (LOG-30's key name)."""
    p = theme.PALETTE
    for index, turn in enumerate(raw_transcript):
        if index > 0:
            tk.Frame(parent, bg=p["border"], height=1).pack(fill=tk.X, padx=12,
                                                             pady=6)
        _render_turn(parent, turn, turn_key=index)


def _render_turn(parent: tk.Widget, turn: dict, *, turn_key: int) -> None:
    p = theme.PALETTE
    role = turn.get("role", "")
    text = str(turn.get("text") or "")

    row = tk.Frame(parent, bg=p["surface"])
    row.pack(fill=tk.X, padx=12, pady=2)

    if role == "narrator":
        # Stage-direction turn (UI-30) — centered italic, no speaker label:
        # never attributed to "AI", since no one actually said it.
        label = tk.Label(row, text=text, font=theme.font(9, "italic"),
                         bg=p["surface"], fg=p["text_muted"], wraplength=440,
                         justify=tk.CENTER, anchor="center")
        label.pack(fill=tk.X)
        label.bind("<Button-3>", lambda e: _copy_to_clipboard(label, text))
        return

    is_learner = role == "user"
    audio_path = str(turn.get(learner_audio_store.TRANSCRIPT_AUDIO_KEY) or "")
    resolved_path = learner_audio_store.resolve(audio_path) if audio_path else None
    has_audio = bool(is_learner and resolved_path)

    header = tk.Frame(row, bg=p["surface"])
    header.pack(fill=tk.X, anchor="w")

    play_btn = None
    if has_audio:
        play_btn = tk.Button(header, text="▶", font=theme.font(9), relief=tk.FLAT,
                             bg=p["surface"], fg=p["primary"], bd=0,
                             cursor="hand2")
        play_btn.pack(side=tk.LEFT, padx=(0, 6))
    else:
        tk.Label(header, text="  ", bg=p["surface"]).pack(side=tk.LEFT, padx=(0, 6))

    speaker_label = t("transcript.you_label", "You") if is_learner else t(
        "transcript.ai_label", "AI")
    tk.Label(header, text=speaker_label, font=theme.font(9, "bold"),
             bg=p["surface"],
             fg=(p["primary"] if is_learner else p["text_muted"])).pack(side=tk.LEFT)

    if has_audio:
        duration = _clip_duration(resolved_path)
        hint = (f"{_format_duration(duration)} · " if duration is not None else "") + \
            t("transcript.tap_to_play_hint", "tap to play · hold to copy")
    else:
        hint = t("transcript.hold_to_copy_hint", "hold to copy")
    tk.Label(header, text=f"  {hint}", font=theme.font(8), bg=p["surface"],
             fg=p["text_subtle"]).pack(side=tk.LEFT)

    body_text = text if is_learner else strip_disclaimer(text)
    body = tk.Label(row, text=body_text, font=theme.font(10), bg=p["surface"],
                    fg=p["text"], wraplength=440, justify=tk.LEFT, anchor="w")
    body.pack(fill=tk.X, anchor="w", pady=(2, 0))

    error_var = tk.StringVar(value="")
    error_label = tk.Label(row, textvariable=error_var, font=theme.font(8),
                           bg=p["surface"], fg=p["danger"], anchor="w")

    if is_learner and not has_audio:
        tk.Label(row, text=t("transcript.no_audio", "No audio for this turn."),
                 font=theme.font(8), bg=p["surface"], fg=p["text_subtle"],
                 anchor="w").pack(fill=tk.X, anchor="w")

    for widget in (header, body):
        widget.bind("<Button-3>", lambda e: _copy_to_clipboard(row, text))

    if play_btn is not None:
        def _toggle_play(_event=None) -> None:
            _play_or_stop(turn_key, resolved_path, play_btn, error_var, error_label)

        play_btn.config(command=_toggle_play)


def _play_or_stop(turn_key, path: str, button: tk.Button, error_var: tk.StringVar,
                  error_label: tk.Label) -> None:
    try:
        from app.voice.audio_io import sounddevice_available
        import sounddevice as sd
    except Exception:
        error_var.set(t("transcript.playback_unavailable", "Playback unavailable."))
        error_label.pack(fill=tk.X, anchor="w")
        return

    if _now_playing["turn_key"] == turn_key:
        sd.stop()
        _now_playing["turn_key"] = None
        button.config(text="▶")
        return

    # Only one clip plays at a time (§액션) — stopping whatever else is
    # playing mirrors Android reusing a single MediaPlayer instance.
    sd.stop()
    if _now_playing.get("button") is not None:
        try:
            _now_playing["button"].config(text="▶")
        except Exception:
            pass

    if not sounddevice_available():
        error_var.set(t("transcript.playback_unavailable", "Playback unavailable."))
        error_label.pack(fill=tk.X, anchor="w")
        return

    try:
        with wave.open(path, "rb") as wf:
            frames = wf.readframes(wf.getnframes())
            rate = wf.getframerate()
        import numpy as np
        samples = np.frombuffer(frames, dtype=np.int16)
        sd.play(samples, samplerate=rate)
    except Exception:
        error_var.set(t("transcript.playback_failed",
                        "Couldn't play this clip — it may be missing or damaged."))
        error_label.pack(fill=tk.X, anchor="w")
        _now_playing["turn_key"] = None
        return

    error_label.pack_forget()
    button.config(text="⏸")
    _now_playing["turn_key"] = turn_key
    _now_playing["button"] = button
