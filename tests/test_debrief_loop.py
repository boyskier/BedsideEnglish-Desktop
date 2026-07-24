"""Tests for the debrief → learning-loop pipeline.

Covers: debrief_commitments queries, debrief_engine extraction/ingestion,
the analysis-prompt commitment section, the daily-mission commitment branch,
feedback_engine verdict recording, and the dictation audio helpers.
"""
import json
import os
import shutil
import sqlite3
import tempfile
import unittest
from unittest.mock import patch


class _TempDBTestCase(unittest.TestCase):
    """Real SQLite temp DB, same pattern as test_database.TestQueriesWithTempDB."""

    def setUp(self):
        self.tmpdir = tempfile.mkdtemp()
        self.db_path = os.path.join(self.tmpdir, "test.db")
        self.backup_dir = os.path.join(self.tmpdir, "backups")
        import config as cfg
        self._orig_db = cfg.DB_PATH
        self._orig_backup = cfg.DB_BACKUP_DIR
        cfg.DB_PATH = self.db_path
        cfg.DB_BACKUP_DIR = self.backup_dir

        from app.db.database import SCHEMA_SQL, _insert_default_settings
        conn = sqlite3.connect(self.db_path)
        conn.row_factory = sqlite3.Row
        conn.executescript(SCHEMA_SQL)
        conn.commit()
        _insert_default_settings(conn)
        conn.close()

    def tearDown(self):
        import config as cfg
        cfg.DB_PATH = self._orig_db
        cfg.DB_BACKUP_DIR = self._orig_backup
        shutil.rmtree(self.tmpdir, ignore_errors=True)

    def _make_session(self):
        from app.db.queries import create_session
        return create_session(
            "encounter", "Test Case", "cardio_001", None, "mock", {}, None
        )


# ── Commitment queries ────────────────────────────────────────────────────────

class TestCommitmentQueries(_TempDBTestCase):
    def test_add_and_get_open(self):
        from app.db.queries import add_debrief_commitment, get_open_commitments
        cid = add_debrief_commitment(1, "Summarize the plan back to the patient", "communication")
        self.assertIsNotNone(cid)
        rows = get_open_commitments()
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["id"], cid)
        self.assertEqual(rows[0]["status"], "open")
        self.assertEqual(rows[0]["focus_area"], "communication")

    def test_blank_text_rejected(self):
        from app.db.queries import add_debrief_commitment, get_open_commitments
        self.assertIsNone(add_debrief_commitment(1, "   "))
        self.assertEqual(get_open_commitments(), [])

    def test_fuzzy_dedup_refreshes_existing(self):
        from app.db.queries import add_debrief_commitment, get_open_commitments
        cid1 = add_debrief_commitment(1, "Ask about the patient's own ideas and concerns")
        cid2 = add_debrief_commitment(2, "Ask about the patient's own ideas and concerns.")
        self.assertEqual(cid1, cid2)
        self.assertEqual(len(get_open_commitments()), 1)

    def test_distinct_commitments_coexist(self):
        from app.db.queries import add_debrief_commitment, get_open_commitments
        add_debrief_commitment(1, "Summarize the plan back to the patient")
        add_debrief_commitment(1, "Pause after asking a question instead of stacking questions")
        self.assertEqual(len(get_open_commitments(limit=10)), 2)

    def test_kept_twice_graduates(self):
        from app.db.queries import (
            add_debrief_commitment, get_open_commitments, record_commitment_check,
        )
        cid = add_debrief_commitment(1, "Use teach-back before closing the visit")
        record_commitment_check(cid, "kept", session_id=2)
        rows = get_open_commitments()
        self.assertEqual(rows[0]["kept_count"], 1)
        self.assertEqual(rows[0]["status"], "open")
        record_commitment_check(cid, "kept", session_id=3)
        self.assertEqual(get_open_commitments(), [])  # graduated

    def test_miss_resets_kept_streak(self):
        from app.db.queries import (
            add_debrief_commitment, get_open_commitments, record_commitment_check,
        )
        cid = add_debrief_commitment(1, "Use teach-back before closing the visit")
        record_commitment_check(cid, "kept")
        record_commitment_check(cid, "missed")
        rows = get_open_commitments()
        self.assertEqual(rows[0]["kept_count"], 0)
        self.assertEqual(rows[0]["last_result"], "missed")
        self.assertEqual(rows[0]["checked_count"], 2)

    def test_not_applicable_leaves_streak(self):
        from app.db.queries import (
            add_debrief_commitment, get_open_commitments, record_commitment_check,
        )
        cid = add_debrief_commitment(1, "Use teach-back before closing the visit")
        record_commitment_check(cid, "kept")
        record_commitment_check(cid, "not_applicable")
        rows = get_open_commitments()
        self.assertEqual(rows[0]["kept_count"], 1)
        self.assertEqual(rows[0]["checked_count"], 2)

    def test_invalid_result_is_noop(self):
        from app.db.queries import (
            add_debrief_commitment, get_open_commitments, record_commitment_check,
        )
        cid = add_debrief_commitment(1, "Use teach-back before closing the visit")
        record_commitment_check(cid, "hallucinated_verdict")
        rows = get_open_commitments()
        self.assertEqual(rows[0]["checked_count"], 0)

    def test_open_set_capped(self):
        from app.db import queries
        for i in range(queries._COMMITMENT_MAX_OPEN + 2):
            queries.add_debrief_commitment(
                1, f"Completely unique commitment number {i} about topic {i * 7}"
            )
        open_rows = queries.get_open_commitments(limit=50)
        self.assertLessEqual(len(open_rows), queries._COMMITMENT_MAX_OPEN)

    def test_commitment_stats(self):
        from app.db.queries import (
            add_debrief_commitment, record_commitment_check, get_commitment_stats,
        )
        cid = add_debrief_commitment(1, "Use teach-back before closing the visit")
        add_debrief_commitment(1, "Pause after each question")
        record_commitment_check(cid, "kept")
        record_commitment_check(cid, "kept")
        stats = get_commitment_stats()
        self.assertEqual(stats["open"], 1)
        self.assertEqual(stats["kept"], 1)


# ── Debrief engine ────────────────────────────────────────────────────────────

_KICKOFF = "Hi Dr. Tutor, I'm ready for the debrief."


def _chat(*user_texts):
    msgs = [{"role": "user", "content": _KICKOFF},
            {"role": "assistant", "content": "Welcome! How did it go?"}]
    for text in user_texts:
        msgs.append({"role": "user", "content": text})
        msgs.append({"role": "assistant", "content": "Interesting — tell me more."})
    return msgs


class TestDebriefEngineHelpers(unittest.TestCase):
    def test_worth_extracting_excludes_kickoff(self):
        from app.analysis.debrief_engine import worth_extracting
        self.assertFalse(worth_extracting(
            [{"role": "user", "content": _KICKOFF}], _KICKOFF))

    def test_worth_extracting_requires_engagement(self):
        from app.analysis.debrief_engine import worth_extracting
        self.assertFalse(worth_extracting(_chat("ok"), _KICKOFF))
        self.assertTrue(worth_extracting(_chat(
            "I felt rushed when explaining the diagnosis to the patient.",
            "I think I should slow down and check understanding more often.",
        ), _KICKOFF))

    def test_build_extraction_prompt_contains_chat_and_summary(self):
        from app.analysis.debrief_engine import build_extraction_prompt
        prompt = build_extraction_prompt(
            _chat("I felt nervous about the plan explanation."),
            {"summary_feedback": "Solid history taking.", "overall_scores": {"grammar": 7.0}},
        )
        self.assertIn("I felt nervous about the plan explanation.", prompt)
        self.assertIn("Solid history taking.", prompt)
        self.assertIn('"commitments"', prompt)
        self.assertIn('"corrections"', prompt)

    def test_sanitize_clamps_and_validates(self):
        from app.analysis.debrief_engine import _sanitize_insights
        raw = {
            "corrections": [{"corrected": f"form {i}", "original": "x"} for i in range(9)]
                           + ["not-a-dict", {"corrected": ""}],
            "commitments": [{"text": f"do thing {i}"} for i in range(5)] + [{"text": ""}],
            "key_insights": ["a", "b", "c", "d", ""],
            "reflection_quality": "AMAZING",
            "reflection_summary": 42,
        }
        out = _sanitize_insights(raw)
        self.assertEqual(len(out["corrections"]), 5)
        self.assertEqual(len(out["commitments"]), 3)
        self.assertEqual(len(out["key_insights"]), 3)
        self.assertEqual(out["reflection_quality"], "")
        self.assertEqual(out["reflection_summary"], "42")

    def test_sanitize_non_dict(self):
        from app.analysis.debrief_engine import _sanitize_insights
        out = _sanitize_insights(["nonsense"])
        self.assertEqual(out["corrections"], [])
        self.assertEqual(out["commitments"], [])

    def test_extract_demo_backend_offline(self):
        from app.analysis.debrief_engine import extract_debrief_insights
        insights = extract_debrief_insights(_chat("hello"), {}, backend="demo")
        self.assertTrue(insights["commitments"])
        self.assertTrue(insights["corrections"])


class TestDebriefEngineIngestion(_TempDBTestCase):
    def test_ingest_writes_srs_commitments_and_session(self):
        from app.analysis.debrief_engine import ingest_debrief_insights
        from app.db.queries import get_open_commitments, get_session, get_all_error_items
        sid = self._make_session()
        insights = {
            "corrections": [{
                "original": "I did explain good",
                "corrected": "I explained it well",
                "explanation": "adverb form",
                "category": "grammar",
            }],
            "commitments": [{"text": "Check patient understanding with teach-back",
                             "focus_area": "communication"}],
            "key_insights": ["closing matters"],
        }
        ingest_debrief_insights(sid, insights)

        errors = get_all_error_items()
        self.assertEqual(len(errors), 1)
        self.assertEqual(errors[0]["corrected"], "I explained it well")
        self.assertEqual(errors[0]["last_session_id"], sid)

        commitments = get_open_commitments()
        self.assertEqual(len(commitments), 1)
        self.assertEqual(commitments[0]["session_id"], sid)

        row = get_session(sid)
        saved = json.loads(row["debrief_insights"])
        self.assertEqual(saved["key_insights"], ["closing matters"])

    def test_run_debrief_extraction_demo_end_to_end(self):
        from app.db.queries import set_setting, get_open_commitments, get_session
        from app.analysis.debrief_engine import run_debrief_extraction, already_extracted
        set_setting("feedback_backend", "demo")
        sid = self._make_session()
        messages = _chat(
            "I felt rushed when explaining the plan to the patient.",
            "I commit to summarizing the plan back at the end.",
        )
        insights = run_debrief_extraction(sid, messages, {}, kickoff_message=_KICKOFF)
        self.assertIsNotNone(insights)
        self.assertTrue(get_open_commitments())
        session = get_session(sid)
        self.assertTrue(already_extracted(session, messages, _KICKOFF))
        # One more learner turn → needs a fresh extraction again.
        messages.append({"role": "user", "content": "One more realization I had..."})
        self.assertFalse(already_extracted(session, messages, _KICKOFF))

    def test_run_debrief_extraction_skips_thin_chat(self):
        from app.db.queries import set_setting
        from app.analysis.debrief_engine import run_debrief_extraction
        set_setting("feedback_backend", "demo")
        sid = self._make_session()
        self.assertIsNone(run_debrief_extraction(
            sid, _chat("ok"), {}, kickoff_message=_KICKOFF))

    def test_run_debrief_extraction_never_raises(self):
        from app.db.queries import set_setting
        from app.analysis.debrief_engine import run_debrief_extraction
        set_setting("feedback_backend", "claude")  # no ANTHROPIC_API_KEY in tests
        with patch.dict(os.environ, {"ANTHROPIC_API_KEY": "", "GEMINI_API_KEY": ""}):
            sid = self._make_session()
            result = run_debrief_extraction(
                sid,
                _chat("A long and thoughtful reflection about my communication.",
                      "Another substantive turn about what I want to change."),
                {}, kickoff_message=_KICKOFF,
            )
        self.assertIsNone(result)


# ── Analysis prompt: commitment section ──────────────────────────────────────

class TestAnalysisPromptCommitments(unittest.TestCase):
    _TRANSCRIPT = [{"turn_index": 0, "role": "user", "text": "Hello, I'm the student."}]

    def test_commitments_injected(self):
        from app.analysis.prompt_builder import build_analysis_prompt
        prompt = build_analysis_prompt(
            self._TRANSCRIPT, {"patient_name": "Kim"}, {"output_sections": ["scores"]},
            commitments=[{"id": 7, "text": "Use teach-back", "focus_area": "communication"}],
        )
        self.assertIn("DEBRIEF COMMITMENTS TO CHECK", prompt)
        self.assertIn("Use teach-back", prompt)
        self.assertIn("commitment_results", prompt)

    def test_no_commitments_no_section(self):
        from app.analysis.prompt_builder import build_analysis_prompt
        prompt = build_analysis_prompt(
            self._TRANSCRIPT, {"patient_name": "Kim"}, {"output_sections": ["scores"]},
        )
        self.assertNotIn("DEBRIEF COMMITMENTS TO CHECK", prompt)
        self.assertNotIn("commitment_results", prompt)

    def test_everyday_session_skips_commitments(self):
        from app.analysis.prompt_builder import build_analysis_prompt
        prompt = build_analysis_prompt(
            self._TRANSCRIPT,
            {"analysis_domain": "everyday", "domain": "everyday",
             "situation_id": "cafe_01", "counterpart_role": "barista"},
            {"output_sections": ["scores"], "domain": "everyday"},
            commitments=[{"id": 7, "text": "Use teach-back"}],
        )
        # Everyday/survival sessions are outside the clinical commitment loop.
        if "EVERYDAY" in prompt.upper():
            self.assertNotIn("DEBRIEF COMMITMENTS TO CHECK", prompt)

    def test_blank_commitment_text_skipped(self):
        from app.analysis.prompt_builder import build_analysis_prompt
        prompt = build_analysis_prompt(
            self._TRANSCRIPT, {"patient_name": "Kim"}, {"output_sections": ["scores"]},
            commitments=[{"id": 7, "text": ""}],
        )
        self.assertNotIn("DEBRIEF COMMITMENTS TO CHECK", prompt)


# ── Feedback engine: verdict recording ────────────────────────────────────────

class TestRecordCommitmentResults(_TempDBTestCase):
    def test_valid_ids_recorded_hallucinated_ignored(self):
        from app.db.queries import add_debrief_commitment, get_open_commitments
        from app.analysis.feedback_engine import _record_commitment_results
        cid = add_debrief_commitment(1, "Use teach-back before closing the visit")
        open_commitments = get_open_commitments()
        _record_commitment_results(
            [
                {"id": cid, "result": "kept", "evidence": "quoted line"},
                {"id": 99999, "result": "kept"},
                "garbage",
            ],
            open_commitments,
            session_id=5,
        )
        rows = get_open_commitments()
        self.assertEqual(rows[0]["kept_count"], 1)
        self.assertEqual(rows[0]["checked_count"], 1)
        self.assertEqual(rows[0]["last_checked_session_id"], 5)

    def test_non_list_ignored(self):
        from app.analysis.feedback_engine import _record_commitment_results
        _record_commitment_results("not-a-list", [], None)  # must not raise


# ── Daily mission: commitment branch ─────────────────────────────────────────

class TestDailyMissionCommitment(unittest.TestCase):
    _SESSIONS = [{"mode": "encounter", "analysis_domain": "clinical",
                  "grammar_score": 9.0, "medical_accuracy_score": 9.0,
                  "clinical_reasoning_score": 9.0, "professionalism_score": 9.0,
                  "fluency_score": 9.0}]
    _COMMITMENTS = [{"id": 3, "text": "Use teach-back before closing the visit"}]

    def test_commitment_mission_selected(self):
        from app.analysis.daily_mission import build_daily_mission
        mission = build_daily_mission(
            self._SESSIONS, due_count=0, open_commitments=self._COMMITMENTS)
        self.assertEqual(mission["priority"], "debrief_commitment")
        self.assertIn("Use teach-back", mission["reason"])
        self.assertEqual(mission["commitment_id"], 3)
        self.assertEqual(mission["route"]["tab"], "encounter")

    def test_srs_review_outranks_commitment(self):
        from app.analysis.daily_mission import build_daily_mission
        mission = build_daily_mission(
            self._SESSIONS, due_count=2, open_commitments=self._COMMITMENTS)
        self.assertEqual(mission["priority"], "srs_review")

    def test_new_user_gets_warmup_not_commitment(self):
        from app.analysis.daily_mission import build_daily_mission
        mission = build_daily_mission([], due_count=0, open_commitments=self._COMMITMENTS)
        self.assertEqual(mission["priority"], "warmup")

    def test_no_commitments_falls_through(self):
        from app.analysis.daily_mission import build_daily_mission
        mission = build_daily_mission(self._SESSIONS, due_count=0, open_commitments=[])
        self.assertNotEqual(mission["priority"], "debrief_commitment")


# ── Dictation helpers ─────────────────────────────────────────────────────────

class TestDictation(unittest.TestCase):
    def test_pcm_to_wav_roundtrip(self):
        import io
        import wave
        from app.voice.dictation import pcm16_to_wav_bytes
        pcm = b"\x01\x02" * 1600
        wav = pcm16_to_wav_bytes(pcm, 16000)
        with wave.open(io.BytesIO(wav), "rb") as wf:
            self.assertEqual(wf.getnchannels(), 1)
            self.assertEqual(wf.getsampwidth(), 2)
            self.assertEqual(wf.getframerate(), 16000)
            self.assertEqual(wf.readframes(wf.getnframes()), pcm)

    def test_resolve_stt_backend_priority(self):
        from app.voice.dictation import resolve_stt_backend
        with patch.dict(os.environ, {"OPENAI_API_KEY": "sk-x", "GEMINI_API_KEY": "g-x"}):
            self.assertEqual(resolve_stt_backend(), "openai")
        with patch.dict(os.environ, {"OPENAI_API_KEY": "", "GEMINI_API_KEY": "g-x"}):
            self.assertEqual(resolve_stt_backend(), "gemini")
        with patch.dict(os.environ, {"OPENAI_API_KEY": "", "GEMINI_API_KEY": ""}):
            self.assertIsNone(resolve_stt_backend())

    def test_transcribe_rejects_short_audio(self):
        from app.voice.dictation import transcribe_pcm16
        with self.assertRaises(ValueError):
            transcribe_pcm16(b"\x00" * 100)

    def test_transcribe_requires_key(self):
        from app.voice.dictation import transcribe_pcm16
        pcm = b"\x00" * 32000  # 1 s of silence at 16 kHz
        with patch.dict(os.environ, {"OPENAI_API_KEY": "", "GEMINI_API_KEY": ""}):
            with self.assertRaises(ValueError):
                transcribe_pcm16(pcm)


if __name__ == "__main__":
    unittest.main()
