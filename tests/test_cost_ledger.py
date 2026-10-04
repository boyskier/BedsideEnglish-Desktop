"""LOG-22 — the cost surface the vectors cannot reach.

`tests/golden/vectors/cost_pricing.golden.json` pins 58 cases against Kotlin: the
per-model tables, the lookup precedence, the modality arithmetic, and the Live
context walk. 17 of 18 deliberate mutations of `cost_tracker` fail at least one.

The eighteenth is here, plus everything that touches the database or the hook —
none of which crosses the language boundary.
"""
from __future__ import annotations

import os
import sqlite3
import tempfile

import pytest

import config
from app.analysis import api_cost_recorder, cost_tracker as ct
from app.api import cost_hook
from app.db import database, queries
from app.voice.voice_api_usage import VoiceApiUsage


@pytest.fixture
def fresh_db(monkeypatch):
    tmpdir = tempfile.mkdtemp()
    monkeypatch.setattr(config, "DB_PATH", os.path.join(tmpdir, "test.db"))
    conn = sqlite3.connect(config.DB_PATH)
    conn.executescript(database.SCHEMA_SQL)
    conn.commit()
    conn.close()
    yield tmpdir
    api_cost_recorder.uninstall()


# ── the one mutation the vectors cannot catch ───────────────────────────────
def test_a_pricing_row_without_a_cache_rate_bills_cache_at_ten_percent():
    """Every row in ALL_MODEL_PRICING states its cache rate, so no vector case
    reaches this fallback — the mutation control proved that by surviving it.

    The branch still has to be right: it is what a future table row that omits
    the rate will be billed at, and getting it wrong would be invisible.
    """
    row = ct.LlmModelPricing("test", "Test Model", 10.00, 40.00, None, ("test-model",))
    original = ct.ALL_MODEL_PRICING[:]
    try:
        ct.ALL_MODEL_PRICING.insert(0, row)
        # 1000 cached at 10% of 10.00 = 0.001; 1000 uncached at 10.00 = 0.01;
        # 500 output at 40.00 = 0.02.
        cost = ct.compute_analysis_cost("test", 2000, 500, 1000, "test-model")
        assert cost == pytest.approx(0.031)
    finally:
        ct.ALL_MODEL_PRICING[:] = original


# ── the ledger: what a session report structurally cannot see ───────────────
def test_a_recorded_call_lands_in_the_ledger(fresh_db):
    api_cost_recorder.record("gemini", "gemini-3.5-flash", "pronunciation_blind",
                             1200, 300, 0.0042, estimated=False)
    (row,) = queries.get_api_usage_events()
    assert row["provider"] == "gemini"
    assert row["operation"] == "pronunciation_blind"
    assert row["input_tokens"] == 1200
    assert row["cost_usd"] == pytest.approx(0.0042)
    assert row["estimated"] == 0


def test_negative_counts_are_clamped_rather_than_stored(fresh_db):
    api_cost_recorder.record("gemini", "m", "tts", -5, -5, -1.0)
    (row,) = queries.get_api_usage_events()
    assert (row["input_tokens"], row["output_tokens"], row["cost_usd"]) == (0, 0, 0.0)


def test_a_ledger_failure_never_reaches_the_caller(monkeypatch):
    """The learner already got their answer from the provider.

    Turning a successful response into an exception over bookkeeping would cost
    them the thing they actually paid for.
    """
    def boom(**kwargs):
        raise sqlite3.OperationalError("database is locked")

    monkeypatch.setattr(queries, "insert_api_usage_event", boom)
    api_cost_recorder.record("gemini", "m", "tts", 1, 1, 0.001)


def test_installing_points_the_hook_at_the_ledger(fresh_db):
    """`cost_hook` has been calling a no-op sink since LOG-31; this is the sink."""
    api_cost_recorder.install()
    cost_hook.record("openai", "gpt-4o-mini-tts", "tts", 0, 0, 0.0015)
    (row,) = queries.get_api_usage_events()
    assert row["operation"] == "tts"


def test_installing_twice_does_not_double_count(fresh_db):
    api_cost_recorder.install()
    api_cost_recorder.install()
    cost_hook.record("openai", "m", "tts", 0, 0, 0.001)
    assert len(queries.get_api_usage_events()) == 1


def test_uninstalling_restores_silence(fresh_db):
    api_cost_recorder.install()
    api_cost_recorder.uninstall()
    cost_hook.record("openai", "m", "tts", 0, 0, 0.001)
    assert queries.get_api_usage_events() == []


def test_spend_since_groups_by_operation_and_provider(fresh_db):
    api_cost_recorder.record("gemini", "m", "pronunciation_blind", 0, 0, 0.01)
    api_cost_recorder.record("gemini", "m", "pronunciation_blind", 0, 0, 0.02)
    api_cost_recorder.record("openai", "m", "tts", 0, 0, 0.005)
    spend = api_cost_recorder.spend_since("")
    assert spend["calls"] == 3
    assert spend["total_cost_usd"] == pytest.approx(0.035)
    assert spend["by_operation"]["pronunciation_blind"] == pytest.approx(0.03)
    assert spend["by_provider"]["openai"] == pytest.approx(0.005)


def test_spend_since_respects_the_cutoff(fresh_db):
    queries.insert_api_usage_event("2026-01-01T00:00:00", "gemini", "m", "old", 0, 0, 9.99)
    queries.insert_api_usage_event("2026-08-19T00:00:00", "gemini", "m", "new", 0, 0, 0.01)
    spend = api_cost_recorder.spend_since("2026-06-01T00:00:00")
    assert spend["calls"] == 1
    assert spend["total_cost_usd"] == pytest.approx(0.01)


def test_purging_bounds_the_one_table_that_grows_forever(fresh_db):
    queries.insert_api_usage_event("2026-01-01T00:00:00", "gemini", "m", "old", 0, 0, 1.0)
    queries.insert_api_usage_event("2026-08-19T00:00:00", "gemini", "m", "new", 0, 0, 1.0)
    assert queries.purge_api_usage_events("2026-06-01T00:00:00") == 1
    assert [r["operation"] for r in queries.get_api_usage_events()] == ["new"]


# ── the session report, now that it walks Live's real billing ───────────────
def session(**fields) -> dict:
    base = {
        "id": 1, "created_at": "2026-08-19T10:00:00", "mode": "encounter",
        "case_name": "Chest pain", "voice_backend": "gemini", "duration_seconds": 300,
        "raw_transcript": "[]", "raw_case_json": "{}", "raw_eval_json": "{}",
    }
    base.update(fields)
    return base


def test_a_gemini_session_without_reported_usage_is_estimated_and_says_so():
    report = ct.build_report_from_session(
        session(), analysis_usage={"input_tokens": 2500, "output_tokens": 900})
    assert report.voice_cost_usd > 0
    assert any("no usage metadata" in note for note in report.notes)


def test_exact_usage_is_priced_rather_than_re_estimated():
    """The estimator exists for sessions the provider said nothing about.

    Re-estimating a session that reported real counts would replace a
    measurement with a model of one.
    """
    report = ct.build_report_from_session(session(
        voice_usage_exact=1,
        voice_model="gemini-3.1-flash-live",
        voice_input_text_tokens=5000,
        voice_input_audio_tokens=40000,
        voice_output_audio_tokens=12000,
    ))
    expected = ct.compute_voice_cost(VoiceApiUsage(
        provider="gemini", model="gemini-3.1-flash-live",
        input_text_tokens=5000, input_audio_tokens=40000, output_audio_tokens=12000))
    assert report.voice_cost_usd == pytest.approx(expected)
    assert not any("no usage metadata" in note for note in report.notes)


def test_the_turn_list_reaches_the_estimator_not_just_a_char_total():
    """Live's bill depends on how many times context was re-processed.

    Two sessions with identical duration and identical total AI characters cost
    different amounts if one had three turns and the other thirty — which is
    exactly what the old duration-times-rate formula could not express.
    """
    long_text = "x" * 300
    few_turns = session(raw_transcript='[{"role":"patient","text":"' + long_text * 3 + '"}]')
    many_turns = session(raw_transcript="[" + ",".join(
        '{"role":"patient","text":"' + long_text + '"}' for _ in range(9)) + "]")
    a = ct.build_report_from_session(few_turns).voice_cost_usd
    b = ct.build_report_from_session(many_turns).voice_cost_usd
    assert b > a


def test_the_stored_analysis_model_decides_the_price():
    cheap = ct.build_report_from_session(
        session(analysis_model="gemini-3.1-flash-lite"),
        analysis_usage={"input_tokens": 2500, "output_tokens": 900})
    dear = ct.build_report_from_session(
        session(analysis_model="gemini-3.5-pro"),
        analysis_usage={"input_tokens": 2500, "output_tokens": 900})
    assert dear.claude_cost_usd > cheap.claude_cost_usd * 5
    assert cheap.analysis_provider == "gemini"


def test_a_mock_session_costs_nothing_and_says_why():
    report = ct.build_report_from_session(
        session(voice_backend="mock"), analysis_usage={"input_tokens": 0, "output_tokens": 0})
    assert report.voice_cost_usd == 0.0
    assert any("no cost" in note for note in report.notes)
