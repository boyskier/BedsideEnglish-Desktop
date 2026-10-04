"""The one HTTP path shared by the report worker — port of Android's
``ReportTransport``.

The Apps Script endpoint is slow by construction (cold start, a redirect to
script.googleusercontent.com, several Sheets round trips per row), so ten
seconds is an ordinary result rather than a fault — nothing waits on this
synchronously; see ``worker.py``.
"""
from __future__ import annotations

import json
import urllib.error
import urllib.request

CONNECT_TIMEOUT_S = 8.0
READ_TIMEOUT_S = 30.0


class ReportRejectedException(Exception):
    """The endpoint understood the request and refused it — retrying the same
    payload cannot help (HTTP 4xx, or a 2xx body with ``{"ok": false}``)."""


def require_supported_endpoint(endpoint: str) -> None:
    if not (endpoint.startswith("https://")
            or endpoint.startswith("http://127.0.0.1")
            or endpoint.startswith("http://localhost")):
        raise ValueError("Report endpoint must use HTTPS")


def post(endpoint: str, payload: str) -> None:
    """Raises :class:`ReportRejectedException` for a permanent rejection;
    any other exception (network error, 5xx, timeout) is worth retrying."""
    require_supported_endpoint(endpoint)
    req = urllib.request.Request(
        endpoint,
        data=payload.encode("utf-8"),
        method="POST",
        headers={"Content-Type": "application/json; charset=utf-8",
                 "Accept": "application/json"},
    )
    try:
        with urllib.request.urlopen(req, timeout=READ_TIMEOUT_S) as response:
            body = response.read().decode("utf-8", "replace")
    except urllib.error.HTTPError as exc:
        if 400 <= exc.code < 500:
            raise ReportRejectedException(
                f"Report endpoint returned HTTP {exc.code}") from None
        raise  # 5xx — transient, worth retrying

    try:
        ok = json.loads(body).get("ok", False)
    except (ValueError, AttributeError):
        ok = False
    if not ok:
        raise ReportRejectedException("Report endpoint rejected the report")
