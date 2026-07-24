"""Best-effort in-app update check against GitHub Releases (Phase 2).

Mirrors the safety posture of :mod:`app.telemetry`:

* **A complete no-op until ``config.GITHUB_REPO`` is set.** The maintainer fills
  that in with the human-action backlog, right before the first public release;
  until then no network call is ever made (reviewers/dogfooding see nothing).
* **Never blocks the UI.** The network request runs on a daemon thread; the
  result is handed to a callback. The Tk caller is responsible for marshalling
  that callback back onto the main loop (``root.after``) — this module never
  imports tkinter, so it stays trivially unit-testable.
* **Every failure swallowed.** Offline, rate-limited, or malformed responses
  simply yield "no update".

No new dependency: uses ``urllib`` (already kept in the frozen build for
telemetry — see MedVoiceTrainer.spec).
"""
from __future__ import annotations

import json
import threading
import urllib.request
from typing import Callable, Optional

import config

_API_TEMPLATE = "https://api.github.com/repos/{repo}/releases/latest"
_TIMEOUT = 6  # seconds — short; a slow check must never make the app feel slow


def is_configured() -> bool:
    """True once the maintainer has set a GitHub ``owner/repo`` to check."""
    return bool((getattr(config, "GITHUB_REPO", "") or "").strip())


def releases_url() -> str:
    """Human-facing releases page for the configured repo (empty if unset)."""
    repo = (getattr(config, "GITHUB_REPO", "") or "").strip()
    return f"https://github.com/{repo}/releases" if repo else ""


def parse_version(value: str) -> tuple:
    """Parse a version/tag string into a comparable numeric tuple.

    Tolerant of a leading ``v`` and trailing pre-release suffixes — only the
    leading run of dotted integers is significant (``"v1.2.3-beta"`` → (1,2,3)).
    Unparseable input yields ``()`` which compares as the lowest version.
    """
    if not value:
        return ()
    s = value.strip().lstrip("vV")
    parts: list[int] = []
    for chunk in s.split("."):
        num = ""
        for ch in chunk:
            if ch.isdigit():
                num += ch
            else:
                break
        if num == "":
            break
        parts.append(int(num))
    return tuple(parts)


def is_newer(remote: str, local: str) -> bool:
    """True if ``remote`` is a strictly higher version than ``local``."""
    return parse_version(remote) > parse_version(local)


def _fetch_latest() -> Optional[dict]:
    """Fetch the latest release metadata, or None on any error."""
    repo = (getattr(config, "GITHUB_REPO", "") or "").strip()
    if not repo:
        return None
    url = _API_TEMPLATE.format(repo=repo)
    req = urllib.request.Request(url, headers={
        "Accept": "application/vnd.github+json",
        "User-Agent": "MedVoiceTrainer",
    })
    try:
        with urllib.request.urlopen(req, timeout=_TIMEOUT) as resp:
            raw = resp.read().decode("utf-8", "replace")
        data = json.loads(raw)
    except Exception:
        return None
    if not isinstance(data, dict):
        return None
    tag = data.get("tag_name") or data.get("name") or ""
    if not tag:
        return None
    return {
        "version": tag,
        "name": data.get("name") or tag,
        "url": data.get("html_url") or releases_url(),
        "notes": (data.get("body") or "")[:2000],
    }


def check_async(callback: Callable[[dict], None],
                current_version: Optional[str] = None) -> Optional[threading.Thread]:
    """Check for a newer release on a daemon thread.

    ``callback`` is invoked **from the worker thread** with the release info
    dict *only when a strictly newer version exists*; the Tk caller must
    re-enter the main loop itself (e.g. ``root.after(0, ...)``). Returns the
    thread (or None if update checks aren't configured — a hard no-op).
    """
    if not is_configured():
        return None
    current = current_version or getattr(config, "APP_VERSION", "0")

    def _run() -> None:
        try:
            info = _fetch_latest()
            if info and is_newer(info["version"], current):
                callback(info)
        except Exception:
            pass  # never let a background check surface an error

    thread = threading.Thread(target=_run, name="update-check", daemon=True)
    thread.start()
    return thread
