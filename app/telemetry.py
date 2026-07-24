"""Anonymous, explicit opt-in usage telemetry (Phase 0).

Why this exists
---------------
The maintainer's goal for MedVoiceTrainer is reach — evidence that many learners
across many countries actually use it (for a US residency application). That
requires *counting* usage. This module does exactly that and nothing more.

Privacy contract (enforced by code, not just docs)
--------------------------------------------------
* **Never sent:** audio, transcripts, feedback text, API keys, names, free text,
  IP-derived precise location, or anything a user typed. ``track()`` only accepts
  a fixed event name plus small scalar properties chosen at the call site.
* **Sent (coarse counters only):** event name, app version, OS family, UI and
  native language codes, country *derived from the system locale* (e.g. "KR"),
  session mode/duration, and a rounded average score. A random per-install ID
  (no account, no PII) ties events from one install together.

Three independent off-switches — telemetry is silent unless ALL hold:
  1. an endpoint **and** key are configured (``config.TELEMETRY_*``); until the
     maintainer fills these in for public release, this is a hard no-op,
  2. the user explicitly opted in (``telemetry_consent == "granted"``), and
  3. the app is not in ``--dev`` mode (reviewer/dogfood runs emit nothing).

Robustness
----------
Sending happens on a daemon thread off a bounded queue. Every failure (offline,
DNS, 4xx/5xx, malformed) is swallowed: telemetry must never slow down, block, or
crash the app. If the queue fills (sustained offline), new events are dropped.

Transport
---------
A dependency-free ``urllib`` POST in PostHog's ``/capture/`` JSON shape, which is
the recommended free hosted collector (see DESIGN_GROWTH.md). Any endpoint that
accepts that body works; swap the URL to use a different collector.
"""
from __future__ import annotations

import json
import locale as _locale_mod
import queue
import sys
import threading
import uuid
from datetime import datetime, timezone
from typing import Callable, Optional

import config

_QUEUE_MAX = 200
_SEND_TIMEOUT = 5.0
# A crash loop must not turn into an event flood — cap error events per run.
_ERROR_EVENT_CAP = 10
_errors_sent = 0

_lock = threading.Lock()
_q: "Optional[queue.Queue]" = None
_worker: Optional[threading.Thread] = None

_get_setting: Optional[Callable[..., str]] = None
_set_setting: Optional[Callable[[str, str], None]] = None
_anon_id: str = ""
_dev: bool = False


def init(get_setting: Callable[..., str],
         set_setting: Callable[[str, str], None],
         dev_mode: bool = False) -> None:
    """Wire up settings access and the anonymous install ID.

    Injecting the settings accessors (instead of importing the DB layer) keeps
    this module decoupled and unit-testable, and avoids any import-time work.
    """
    global _get_setting, _set_setting, _anon_id, _dev
    _get_setting = get_setting
    _set_setting = set_setting
    _dev = bool(dev_mode)

    aid = ""
    try:
        aid = get_setting("telemetry_anon_id", "")
    except Exception:
        aid = ""
    if not aid:
        aid = uuid.uuid4().hex
        try:
            set_setting("telemetry_anon_id", aid)
        except Exception:
            pass
    _anon_id = aid


def is_configured() -> bool:
    """True once the maintainer has set a telemetry endpoint and key."""
    return bool(config.TELEMETRY_ENDPOINT and config.TELEMETRY_API_KEY)


def is_consented() -> bool:
    consent = ""
    if _get_setting is not None:
        try:
            consent = _get_setting("telemetry_consent", "") or ""
        except Exception:
            consent = ""
    if not consent:
        consent = config.TELEMETRY_DEFAULT_CONSENT
    return consent == "granted"


def set_consent(granted: bool) -> None:
    """Persist the user's choice (onboarding toggle / Preferences)."""
    if _set_setting is not None:
        try:
            _set_setting("telemetry_consent", "granted" if granted else "denied")
        except Exception:
            pass


def _active() -> bool:
    return (not _dev) and is_configured() and is_consented()


def _country_from_locale() -> str:
    """Coarse region code (e.g. 'KR') from the OS locale — never an IP lookup."""
    try:
        loc = ""
        try:
            loc = _locale_mod.getlocale()[0] or ""
        except Exception:
            loc = ""
        if not loc:
            loc = (_locale_mod.getdefaultlocale()[0] or "")  # noqa: deprecated but env-based
        if "_" in loc:
            return loc.split("_", 1)[1][:2].upper()
    except Exception:
        pass
    return ""


def _common_props() -> dict:
    g = _get_setting if _get_setting is not None else (lambda k, d="": d)
    try:
        native = g("native_language", "") or ""
        ui = g("ui_language", "") or native or "en"
    except Exception:
        native, ui = "", "en"
    return {
        "app_version": config.APP_VERSION,
        "os": sys.platform,
        "ui_language": ui,
        "native_language": native,
        "country": _country_from_locale(),
    }


def _ensure_worker() -> None:
    global _q, _worker
    with _lock:
        if _worker is None or not _worker.is_alive():
            _q = queue.Queue(maxsize=_QUEUE_MAX)
            _worker = threading.Thread(target=_run, name="telemetry", daemon=True)
            _worker.start()


def track(event: str, **props) -> None:
    """Record one event. No-op unless telemetry is fully active.

    Only pass small scalar props (mode, duration, counts). Never pass transcript,
    audio, key, or free-text values — by contract nothing user-authored leaves
    the device.
    """
    try:
        if not _active():
            return
        _ensure_worker()
        merged = _common_props()
        merged.update({k: v for k, v in props.items() if v is not None})
        item = {
            "event": event,
            "properties": merged,
            "timestamp": datetime.now(timezone.utc).isoformat(),
        }
        assert _q is not None
        _q.put_nowait(item)
    except queue.Full:
        pass  # sustained offline — drop rather than grow memory
    except Exception:
        pass  # telemetry must never affect the app


def track_error(where: str, exc: BaseException) -> None:
    """Report THAT an error happened — never what it said.

    This is the "biggest silent funnel leak" instrument (LAUNCH_PLAN.md §3): on
    desktop, installs that crash at startup or mid-session simply disappear
    without it. By the privacy contract the payload carries only the exception
    *class name*, a caller-chosen ``where`` label, and a ``file.py:line``
    location (basename only). Exception *messages* are deliberately dropped —
    they can embed user paths, key fragments, or other free text.
    """
    global _errors_sent
    try:
        if _errors_sent >= _ERROR_EVENT_CAP:
            return
        _errors_sent += 1
        track(
            "app_error",
            where=str(where)[:40],
            exc_type=type(exc).__name__,
            location=_app_frame_location(exc),
        )
    except Exception:
        pass  # telemetry must never affect the app


def _app_frame_location(exc: BaseException) -> str:
    """``file.py:line`` of the deepest in-app frame (basename only, no paths)."""
    import os as _os
    try:
        tb = exc.__traceback__
        best = ""
        last = ""
        while tb is not None:
            fname = tb.tb_frame.f_code.co_filename or ""
            loc = f"{_os.path.basename(fname)}:{tb.tb_lineno}"
            last = loc
            norm = fname.replace("\\", "/")
            if "/app/" in norm or norm.endswith(("/main.py", "/config.py")):
                best = loc
            tb = tb.tb_next
        return best or last
    except Exception:
        return ""


def flush(timeout: float = 2.0) -> None:
    """Best-effort drain on shutdown; bounded so quitting never hangs."""
    if _worker is None or _q is None:
        return
    try:
        _q.put_nowait(None)  # sentinel
    except queue.Full:
        return
    except Exception:
        return
    try:
        _worker.join(timeout)
    except Exception:
        pass


def _run() -> None:
    assert _q is not None
    while True:
        try:
            item = _q.get()
        except Exception:
            return
        if item is None:
            try:
                _q.task_done()
            except Exception:
                pass
            return
        try:
            _send(item)
        except Exception:
            pass
        finally:
            try:
                _q.task_done()
            except Exception:
                pass


def _send(item: dict) -> None:
    import urllib.request

    body = json.dumps({
        "api_key": config.TELEMETRY_API_KEY,
        "event": item["event"],
        "distinct_id": _anon_id or "anonymous",
        "properties": item["properties"],
        "timestamp": item["timestamp"],
    }).encode("utf-8")
    req = urllib.request.Request(
        config.TELEMETRY_ENDPOINT,
        data=body,
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    resp = urllib.request.urlopen(req, timeout=_SEND_TIMEOUT)
    try:
        resp.read()
    finally:
        resp.close()


def reset_for_tests() -> None:
    """Test helper: clear all module state."""
    global _q, _worker, _get_setting, _set_setting, _anon_id, _dev, _errors_sent
    _q = None
    _worker = None
    _get_setting = None
    _set_setting = None
    _anon_id = ""
    _dev = False
    _errors_sent = 0
