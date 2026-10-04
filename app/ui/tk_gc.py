"""Run Python's cyclic garbage collector on the Tk thread only.

CPython starts a collection in whichever thread happens to allocate when a
generation threshold trips — very often one of this app's worker threads (the
voice loop, audio playback, analysis, TTS). If that collection frees an
unreachable Tk object (a ``StringVar``, a ``PhotoImage``, a closed window's
callbacks), its finalizer calls into Tcl from the wrong thread and Tcl aborts
the whole process ("Tcl_AsyncDelete: async handler deleted by the wrong
thread" / ``Fatal Python error: Aborted``). That shows up as a random crash a
few minutes into real use and never in a short test run.

The fix is the standard one for threaded tkinter apps: switch automatic
collection off and collect from the Tk event loop instead. Reference counting
still frees ordinary objects immediately; only reference cycles wait for the
next pass. Objects alive once the UI is built are frozen into the permanent
generation so the occasional full pass stays cheap.
"""
from __future__ import annotations

import gc
import tkinter as tk

#: Young-generation pass interval. Sub-millisecond, so it never janks the UI.
YOUNG_INTERVAL_MS = 1000
#: Every Nth young pass also sweeps generation 1, every Mth runs a full pass.
MIDDLE_EVERY = 10
FULL_EVERY = 120


def install(root: tk.Misc, *, freeze: bool = True) -> None:
    """Disable automatic GC and drive collection from ``root``'s event loop."""
    gc.disable()
    if freeze:
        # Everything allocated while building the UI lives for the whole run;
        # leaving it out of every full pass keeps those passes short.
        gc.collect()
        gc.freeze()
    state = {"ticks": 0}

    def _tick() -> None:
        state["ticks"] += 1
        ticks = state["ticks"]
        if ticks % FULL_EVERY == 0:
            gc.collect(2)
        elif ticks % MIDDLE_EVERY == 0:
            gc.collect(1)
        else:
            gc.collect(0)
        try:
            root.after(YOUNG_INTERVAL_MS, _tick)
        except tk.TclError:
            pass  # root destroyed: the app is exiting

    root.after(YOUNG_INTERVAL_MS, _tick)
