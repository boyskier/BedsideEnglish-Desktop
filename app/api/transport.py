"""The one place ``app/api`` speaks HTTP — ledger LOG-31.

Port of the ``HttpURLConnection`` boilerplate repeated in every Android service
file. Collapsing it here keeps the interesting part of each service (its payload
shape and its response parsing) readable, and guarantees that a non-2xx response
becomes an :class:`~app.api.errors.ApiRequestException` on *every* path rather
than on the ones someone remembered.

**Timeouts.** Kotlin sets ``connectTimeout`` and ``readTimeout`` separately.
``urllib`` has one socket timeout covering both, so callers pass the read budget
— the larger of the two in every Kotlin call site — and a slow connect is
charged against it. The audio paths, which pass a genuine deadline, are the
reason this is spelled out rather than left at the default.
"""
from __future__ import annotations

import urllib.error
import urllib.request
from typing import Mapping

from app.api import errors

#: Kotlin's NETWORK_CONNECT_TIMEOUT_MS / NETWORK_READ_TIMEOUT_MS.
CONNECT_TIMEOUT_S = 15.0
READ_TIMEOUT_S = 60.0


def request_bytes(
    url: str,
    *,
    provider: str,
    method: str = "POST",
    headers: Mapping[str, str] | None = None,
    body: bytes | None = None,
    timeout: float = READ_TIMEOUT_S,
) -> bytes:
    """Perform one request, returning the response body.

    A non-2xx status is raised as :class:`~app.api.errors.ApiRequestException`,
    classified from the status code and the error body — and the body itself is
    dropped at that boundary, so it can never reach a UI caller.
    """
    req = urllib.request.Request(url, data=body, method=method)
    for name, value in (headers or {}).items():
        req.add_header(name, value)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as response:
            return response.read()
    except urllib.error.HTTPError as exc:
        try:
            detail = exc.read().decode("utf-8", "replace")
        except Exception:
            detail = ""
        raise errors.from_http_response(provider, exc.code, detail) from None


def request_text(
    url: str,
    *,
    provider: str,
    method: str = "POST",
    headers: Mapping[str, str] | None = None,
    body: bytes | None = None,
    timeout: float = READ_TIMEOUT_S,
) -> str:
    return request_bytes(
        url,
        provider=provider,
        method=method,
        headers=headers,
        body=body,
        timeout=timeout,
    ).decode("utf-8", "replace")


def json_headers(extra: Mapping[str, str]) -> dict:
    headers = {"Content-Type": "application/json"}
    headers.update(extra)
    return headers
