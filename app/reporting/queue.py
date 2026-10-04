"""The durable hand-off between a report dialog and the retry worker.

A row here is what makes a dialog's "reported" confirmation true even under a
dropped network or an app close before delivery — port of Android's
``PendingReportQueue``, as a SQLite table instead of one file per report.
"""
from __future__ import annotations

from datetime import datetime, timezone

from app.db.database import get_connection


def enqueue(report_id: str, endpoint: str, payload: str) -> None:
    conn = get_connection()
    try:
        conn.execute(
            "INSERT OR IGNORE INTO pending_reports "
            "(report_id, endpoint, payload, attempts, created_at) "
            "VALUES (?, ?, ?, 0, ?)",
            (report_id, endpoint, payload, datetime.now(timezone.utc).isoformat()),
        )
        conn.commit()
    finally:
        conn.close()


def all_pending() -> list[dict]:
    """Every row still awaiting delivery, oldest first."""
    conn = get_connection()
    try:
        rows = conn.execute(
            "SELECT report_id, endpoint, payload, attempts FROM pending_reports "
            "ORDER BY created_at ASC"
        ).fetchall()
        return [dict(row) for row in rows]
    finally:
        conn.close()


def bump_attempts(report_id: str) -> int:
    """Increments and returns the new attempt count."""
    conn = get_connection()
    try:
        conn.execute(
            "UPDATE pending_reports SET attempts = attempts + 1 WHERE report_id = ?",
            (report_id,),
        )
        conn.commit()
        row = conn.execute(
            "SELECT attempts FROM pending_reports WHERE report_id = ?", (report_id,),
        ).fetchone()
        return row["attempts"] if row else 0
    finally:
        conn.close()


def delete(report_id: str) -> None:
    """Delivered, permanently rejected, or given up on — either way, done."""
    conn = get_connection()
    try:
        conn.execute("DELETE FROM pending_reports WHERE report_id = ?", (report_id,))
        conn.commit()
    finally:
        conn.close()
