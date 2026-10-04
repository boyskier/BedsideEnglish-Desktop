"""Delivers a queued report away from any dialog — port of Android's
``ReportUploadWorker`` (WorkManager's durability, without WorkManager: this
app's process life is short enough that a queue table plus a startup flush
covers the same "survives being closed mid-retry" guarantee).
"""
from __future__ import annotations

import threading
import time

from app.reporting import queue
from app.reporting.transport import ReportRejectedException, post

MAX_ATTEMPTS = 5
BACKOFF_SECONDS = 30.0

# Indirection points so tests can substitute a fake transport / instant sleep
# without touching real time or the network.
_post = post
_sleep = time.sleep


def _deliver_with_retries(report_id: str, endpoint: str, payload: str) -> None:
    """Runs the full attempt loop synchronously (a background thread's target,
    or called directly in a test — never on a UI thread)."""
    attempt = 0
    while True:
        try:
            _post(endpoint, payload)
        except ReportRejectedException:
            # The endpoint understood and refused it; retrying cannot change
            # that answer.
            queue.delete(report_id)
            return
        except Exception:
            attempt = queue.bump_attempts(report_id)
            if attempt >= MAX_ATTEMPTS:
                queue.delete(report_id)
                return
            _sleep(BACKOFF_SECONDS * (2 ** (attempt - 1)))
            continue
        else:
            queue.delete(report_id)
            return


def submit_in_background(report_id: str, endpoint: str, payload: str) -> None:
    """Returns immediately: enqueues durably, then attempts delivery on a
    daemon thread. The dialog's success screen is true the moment this
    returns — the row on disk is what backs that promise, not the network
    call, which may still be retrying long after the dialog is closed."""
    queue.enqueue(report_id, endpoint, payload)
    threading.Thread(
        target=_deliver_with_retries, args=(report_id, endpoint, payload),
        daemon=True,
    ).start()


def retry_pending_reports_async() -> None:
    """Re-attempts every report still sitting in the queue from a previous
    run (the app was closed, or a prior attempt was mid-retry) — called once
    at app startup so a queued report is not silently abandoned forever."""
    for row in queue.all_pending():
        threading.Thread(
            target=_deliver_with_retries,
            args=(row["report_id"], row["endpoint"], row["payload"]),
            daemon=True,
        ).start()
