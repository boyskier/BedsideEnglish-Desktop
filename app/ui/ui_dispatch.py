"""Deliver a background worker's result back onto the Tk main thread safely.

Worker threads in this app (key checks, TTS, deep reviews, transcript fetches)
hand their result to the UI with ``widget.after(0, ...)``. Two things go wrong
with the bare form in real use:

* the learner closes the window before the network returns — the callback then
  touches destroyed widgets and raises ``TclError: invalid command name``, which
  surfaces as an "unexpected error" dialog for a perfectly normal action;
* the whole app is closing — ``after`` itself raises ``RuntimeError: main thread
  is not in main loop`` inside the worker.

``call_soon`` drops the callback in both cases instead.
"""
from __future__ import annotations

import tkinter as tk
from typing import Any, Callable


def _alive(widget: tk.Misc) -> bool:
    try:
        return bool(widget.winfo_exists())
    except (tk.TclError, RuntimeError):
        return False


def call_soon(widget: tk.Misc, fn: Callable[..., Any], *args: Any) -> None:
    """Run ``fn(*args)`` on the Tk thread, unless ``widget`` is gone by then."""

    def _run() -> None:
        if _alive(widget):
            fn(*args)

    try:
        widget.after(0, _run)
    except (tk.TclError, RuntimeError):
        pass
