"""LOG-22 — the durable ledger of billable calls that are not the session analysis.

Port of Android ``analysis/ApiCostRecorder.kt``.

The session cost report answers "what did the sessions I finished cost". That is
not the same question as "what did today cost": pronunciation checks, spoken-redo
judgements, TTS, model-list fetches and transcription all bill, none of them
belong to a finished session row, and before this every one of them was
invisible. A learner watching a free-tier quota drain had nothing to look at.

:mod:`app.api.cost_hook` has been calling into a no-op sink since LOG-31 — every
service in ``app/api/`` already announces itself. This module is the sink.

Writes are best-effort and never raise: a ledger failure must not turn a
successful provider response into an error for the learner.
"""
from __future__ import annotations

import threading
from datetime import datetime, timezone
from typing import Any

from app.api import cost_hook

_lock = threading.Lock()
_installed = False


def record(
    provider: str,
    model: str,
    operation: str,
    input_tokens: int = 0,
    output_tokens: int = 0,
    cost_usd: float = 0.0,
    estimated: bool = False,
) -> None:
    """Append one billed call to the ledger."""
    from app.db import queries

    try:
        queries.insert_api_usage_event(
            created_at=datetime.now(timezone.utc).replace(tzinfo=None).strftime(
                "%Y-%m-%dT%H:%M:%S"),
            provider=str(provider or ""),
            model=str(model or ""),
            operation=str(operation or ""),
            input_tokens=max(0, int(input_tokens or 0)),
            output_tokens=max(0, int(output_tokens or 0)),
            cost_usd=max(0.0, float(cost_usd or 0.0)),
            estimated=bool(estimated),
        )
    except Exception:
        pass


def install() -> None:
    """Point :mod:`app.api.cost_hook` at this ledger. Idempotent.

    Called once at startup. Installing twice would double-count every call, so
    the guard is not decoration.
    """
    global _installed
    with _lock:
        if _installed:
            return
        cost_hook.set_sink(record)
        _installed = True


def uninstall() -> None:
    """Restore the no-op sink. For tests, and for a shutdown that wants silence."""
    global _installed
    with _lock:
        cost_hook.set_sink(None)
        _installed = False


def is_installed() -> bool:
    return _installed


def spend_since(since_iso: str) -> dict[str, Any]:
    """Totals over the ledger since a timestamp, for the cost screen (UI-06).

    Timestamps compare as plain strings because they are all written here in the
    same fixed-width UTC format — the same reasoning as the pronunciation
    progress log.
    """
    from app.db import queries

    try:
        rows = queries.get_api_usage_events(since_iso)
    except Exception:
        return {"total_cost_usd": 0.0, "calls": 0, "by_operation": {}, "by_provider": {}}

    by_operation: dict[str, float] = {}
    by_provider: dict[str, float] = {}
    total = 0.0
    for row in rows:
        cost = float(row.get("cost_usd") or 0.0)
        total += cost
        operation = str(row.get("operation") or "unknown")
        provider = str(row.get("provider") or "unknown")
        by_operation[operation] = by_operation.get(operation, 0.0) + cost
        by_provider[provider] = by_provider.get(provider, 0.0) + cost
    return {
        "total_cost_usd": round(total, 6),
        "calls": len(rows),
        "by_operation": {k: round(v, 6) for k, v in by_operation.items()},
        "by_provider": {k: round(v, 6) for k, v in by_provider.items()},
    }


__all__ = ["install", "is_installed", "record", "spend_since", "uninstall"]
