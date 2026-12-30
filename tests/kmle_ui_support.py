"""Shared fixtures for the Korean CPX screen tests (`tests/test_kmle_*_ui.py`).

Every test here builds real Tk widgets against the real `data/` content and a
throw-away database. The root stays withdrawn, so "is it on screen" is asked of
the geometry manager (`kmle_common.packed`), never of `winfo_ismapped()`.

Nothing reaches the network: `--dev` wiring gives the station the scripted mock
patient and the scripted grader, and the chime, message boxes and choice dialogs
are replaced with recorders.
"""
from __future__ import annotations

import time
import tkinter as tk
from tkinter import ttk
from types import SimpleNamespace

import pytest

EXAM_TURN = "배를 눌러 보겠습니다. 아랫배를 촉진하겠습니다."
STATION = "dysuria"


def pump(root: tk.Misc, until, timeout: float = 12.0) -> bool:
    """Spin the Tk loop until `until()` is true (worker results land through `after`)."""
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        root.update()
        if until():
            return True
        time.sleep(0.01)
    return bool(until())


def say(station, role: str, text: str) -> None:
    """Deliver one transcribed turn to a running station, as the voice client would."""
    station._handle_event({
        "type": "transcript", "role": role, "text": text,
        "turn_index": len(station._transcript),
    })


def run_station(env, home, *, turns=None, launch=None, expect_page: str = "result"):
    """Enter a station, hold a short conversation, finish it, and wait for grading.

    Returns the launch that was played.
    """
    from app.analysis import kmle_session

    launch = launch or kmle_session.prepare_session(STATION)
    assert home.start_station(launch) is True
    station = home.station
    for role, text in turns or (
        ("user", "안녕하세요, 학생의사입니다. 어떻게 오셨어요?"),
        ("patient", "소변볼 때 아파서 왔어요."),
        ("user", EXAM_TURN),
        ("patient", "네."),
    ):
        say(station, role, text)
    station._on_stop()
    assert pump(env.root, lambda: home.page == expect_page and not station.grading), home.page
    return launch


_shared_root = None


def new_tk(build=tk.Tk, attempts: int = 6):
    """`build()` a Tk root, retrying the start-up failure this suite is known for.

    Creating interpreter after interpreter in one process now and then fails with
    "Can't find a usable tk.tcl" on Windows. A second attempt succeeds; only a
    machine with no display at all fails every time, and that is a skip.
    """
    error = None
    for _ in range(attempts):
        try:
            return build()
        except tk.TclError as exc:
            error = exc
            time.sleep(0.3)
    pytest.skip(f"Tk display unavailable: {error}")


def shared_root() -> tk.Tk:
    """One withdrawn root for every CPX screen test, instead of one per test.

    Each `tk.Tk()` is a fresh Tcl interpreter that is never fully given back, and
    a long run of them is what makes later tests fail to start Tk at all.
    """
    global _shared_root
    if _shared_root is None:
        root = new_tk()
        root.withdraw()
        from app.ui import theme

        theme.apply(root)
        _shared_root = root
    return _shared_root


@pytest.fixture
def cpx(tmp_path, monkeypatch):
    root = shared_root()
    # Widgets and variables created without a master must land on this root for
    # the length of the test, and on nobody's afterwards: other test files build
    # their own roots and expect theirs to become the default (which tkinter only
    # does when there is none). Cleared again in the teardown below.
    tk._default_root = root

    import config
    from app.db.database import init_db
    from app.i18n import reset_for_tests

    monkeypatch.setattr(config, "DB_PATH", str(tmp_path / "cpx.db"))
    # finalize_* copies the database into the backup folder; keep that out of the
    # real one (it would also prune the learner's own backups).
    monkeypatch.setattr(config, "DB_BACKUP_DIR", str(tmp_path / "backups"))
    init_db()
    reset_for_tests("en")

    from app.ui import kmle_chime, kmle_history_tab, kmle_home_tab
    from app.ui import kmle_common

    env = SimpleNamespace(root=root, notebook=ttk.Notebook(root), chimes=[], messages=[], choices=[])
    monkeypatch.setattr(kmle_chime, "play", lambda double: env.chimes.append(double))
    for module in (kmle_home_tab, kmle_history_tab):
        for name in ("showinfo", "showwarning", "showerror"):
            monkeypatch.setattr(
                module.messagebox, name,
                lambda title, message="", _kind=name, **_kw: env.messages.append((_kind, message)),
            )

    def no_dialog(_parent, title, _body, _choices):
        # A modal would block the test; anything that reaches one is recorded and declined.
        env.choices.append(title)
        return None

    monkeypatch.setattr(kmle_common, "choice_dialog", no_dialog)

    yield env

    for child in root.winfo_children():
        try:
            child.destroy()
        except tk.TclError:
            pass
    try:
        root.update()
    except tk.TclError:
        pass
    if tk._default_root is root:
        tk._default_root = None


@pytest.fixture
def home(cpx):
    from app.ui.kmle_home_tab import KmleHomeTab

    tab = KmleHomeTab(cpx.notebook, dev_mode=True)
    cpx.notebook.add(tab.frame, text="스테이션")
    tab.ensure_library()  # what selecting the tab does in the app
    cpx.root.update()
    yield tab
    if tab.station._running:
        tab.station._on_stop(discard=True)
        pump(cpx.root, lambda: False, timeout=0.8)
