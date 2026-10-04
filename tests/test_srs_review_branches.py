"""LOG-06 — the four branches of a review verdict.

`update_error_item_review` is the desktop's `MainViewModel.submitSrsAnswer`.
Until the spoken-redo panel existed it only had two of Android's four branches,
because nothing on the desktop could produce the other two: no caller passed
``counts_toward_mastery=False``, and no state was ever ``observed``.
"""
from __future__ import annotations

import os
import sqlite3
import tempfile

import pytest

import config
from app.analysis import srs_engine
from app.db import database, queries


@pytest.fixture
def fresh_db(monkeypatch):
    tmpdir = tempfile.mkdtemp()
    monkeypatch.setattr(config, "DB_PATH", os.path.join(tmpdir, "test.db"))
    conn = sqlite3.connect(config.DB_PATH)
    conn.executescript(database.SCHEMA_SQL)
    conn.commit()
    conn.close()
    return tmpdir


def one_item(corrected: str = "I will give you pain medicine") -> str:
    (key,) = tuple(srs_engine.ingest_corrections(
        [{"corrected": corrected, "category": "grammar",
          "original": "I give pain killer"}], session_id=1))
    return key


def row(key: str) -> dict:
    return next(item for item in queries.get_all_error_items() if item["key"] == key)


def test_a_normal_pass_advances_the_streak(fresh_db):
    key = one_item()
    queries.update_error_item_review(key, True)
    assert row(key)["correct_streak"] == 1
    assert row(key)["interval_days"] == 3


def test_a_redo_pass_leaves_the_streak_alone(fresh_db):
    """The branch this item added.

    A redo said seconds after reading the correction is encoding practice. If it
    advanced the streak, three redos in one sitting would mark a phrase mastered
    that the learner has never once recalled unprompted.
    """
    key = one_item()
    before = row(key)["correct_streak"]
    queries.update_error_item_review(key, True, counts_toward_mastery=False)
    after = row(key)
    assert after["correct_streak"] == before
    assert after["state"] == "learning"
    assert after["interval_days"] == 1


def test_a_redo_pass_still_counts_as_a_repetition(fresh_db):
    """It is not free: the item was seen, and the transfer drill rotates on that."""
    key = one_item()
    before = row(key)["seen_count"]
    queries.update_error_item_review(key, True, counts_toward_mastery=False)
    assert row(key)["seen_count"] == before + 1


def test_a_pass_on_an_observed_item_defers_instead_of_scheduling(fresh_db):
    """A finding seen once and immediately re-said right is probably transient.

    Keep it as evidence, but do not put homework on the learner's queue until a
    later session sees the same thing again.
    """
    key = one_item()
    conn = sqlite3.connect(config.DB_PATH)
    conn.execute("UPDATE error_items SET state='observed' WHERE key=?", (key,))
    conn.commit()
    conn.close()

    queries.update_error_item_review(key, True, counts_toward_mastery=False)
    after = row(key)
    assert after["state"] == "observed"
    assert after["interval_days"] == 7
    assert after["correct_streak"] == 1


def test_an_observed_item_that_fails_falls_to_the_normal_lapse_branch(fresh_db):
    key = one_item()
    conn = sqlite3.connect(config.DB_PATH)
    conn.execute("UPDATE error_items SET state='observed' WHERE key=?", (key,))
    conn.commit()
    conn.close()

    queries.update_error_item_review(key, False)
    after = row(key)
    assert after["state"] == "learning"
    assert after["lapses"] == 1


def test_a_failure_resets_the_streak_and_counts_a_lapse(fresh_db):
    key = one_item()
    queries.update_error_item_review(key, True)
    queries.update_error_item_review(key, False)
    after = row(key)
    assert after["correct_streak"] == 0
    assert after["lapses"] == 1
    assert after["interval_days"] == 1


def test_every_branch_records_that_the_item_was_seen(fresh_db):
    """Android increments seenCount in all four branches; the desktop used to
    increment it in none of them, so a reviewed item looked untouched."""
    key = one_item()
    start = row(key)["seen_count"]
    queries.update_error_item_review(key, True)
    queries.update_error_item_review(key, False)
    queries.update_error_item_review(key, True, counts_toward_mastery=False)
    assert row(key)["seen_count"] == start + 3


def test_an_unknown_key_is_a_no_op(fresh_db):
    queries.update_error_item_review("no-such-key", True)
    assert queries.get_all_error_items() == []
