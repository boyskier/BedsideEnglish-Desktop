import json
import os
import traceback
from typing import Optional

from app.analysis.prompt_builder import build_analysis_prompt
from app.db.database import log_event


def _parse_analysis_json(raw_text: str) -> dict:
    """Parse an LLM JSON response, tolerating markdown and trailing commas.

    Trailing commas are a common, unambiguous model formatting slip.  The
    scanner deliberately leaves comma-like text inside JSON strings untouched.
    """
    import re

    match = re.search(r"\{.*\}", raw_text or "", re.DOTALL)
    candidate = match.group(0) if match else (raw_text or "").strip()
    try:
        return json.loads(candidate)
    except json.JSONDecodeError as original_error:
        repaired = []
        in_string = False
        escaped = False
        i = 0
        while i < len(candidate):
            char = candidate[i]
            if in_string:
                repaired.append(char)
                if escaped:
                    escaped = False
                elif char == "\\":
                    escaped = True
                elif char == '"':
                    in_string = False
                i += 1
                continue
            if char == '"':
                in_string = True
            if char == ",":
                j = i + 1
                while j < len(candidate) and candidate[j].isspace():
                    j += 1
                if j < len(candidate) and candidate[j] in "}]":
                    i += 1
                    continue
            repaired.append(char)
            i += 1
        try:
            return json.loads("".join(repaired))
        except json.JSONDecodeError:
            pass
        salvaged = _salvage_truncated_json(candidate)
        if salvaged is not None:
            try:
                log_event(
                    "WARNING",
                    "Analysis JSON was cut off mid-response "
                    f"({len(candidate)} chars); salvaged the complete leading "
                    f"sections ({len(salvaged)} top-level keys).",
                )
            except Exception:
                pass
            return salvaged
        raise original_error


def _salvage_truncated_json(candidate: str) -> Optional[dict]:
    """Recover the parseable prefix of a JSON response cut off mid-generation.

    Gemini occasionally stops mid-string with a normal finish reason, losing
    the tail of the response. The leading sections (overall scores, most
    corrections) are complete and far more useful than a hard failure, so:
    walk the text recording safe cut points (positions just after a closed
    string / object / array), then from the latest cut point backwards drop
    the dangling fragment, close the still-open brackets, and re-parse. Cut
    points that land after an object key (not a value) simply fail to parse
    and the scan moves one point earlier.
    """
    cut_points: list[tuple[int, list[str]]] = []  # (end index, open-bracket stack)
    stack: list[str] = []
    in_string = False
    escaped = False
    for i, char in enumerate(candidate):
        if in_string:
            if escaped:
                escaped = False
            elif char == "\\":
                escaped = True
            elif char == '"':
                in_string = False
                cut_points.append((i + 1, stack.copy()))
            continue
        if char == '"':
            in_string = True
        elif char in "{[":
            stack.append(char)
        elif char in "}]":
            if stack:
                stack.pop()
            cut_points.append((i + 1, stack.copy()))
    for pos, open_stack in reversed(cut_points[-60:]):
        prefix = candidate[:pos].rstrip().rstrip(",")
        closing = "".join("}" if c == "{" else "]" for c in reversed(open_stack))
        try:
            result = json.loads(prefix + closing)
        except json.JSONDecodeError:
            continue
        if isinstance(result, dict) and result:
            return result
    return None


def _resolve_feedback_backend() -> str:
    """Return the user-selected feedback provider, defaulting to Gemini.

    Guarded so a missing/uninitialized settings DB (e.g. in unit tests) falls
    back to Gemini rather than raising.

    If the selected provider is missing its API key but GEMINI_API_KEY is present,
    automatically falls back to 'gemini' for a seamless "one-key" experience.
    """
    import os
    import config
    try:
        from app.db.queries import get_setting
        default_backend = getattr(config, "DEFAULT_FEEDBACK_BACKEND", "gemini")
        backend = get_setting("feedback_backend", default_backend)
    except Exception:
        backend = "gemini"
    if backend not in ("claude", "gemini", "openai", "demo"):
        backend = "gemini"

    # Automatic fallback if the selected backend's key is missing, but Gemini key is available
    if backend != "demo" and backend != "gemini":
        gemini_key = os.environ.get("GEMINI_API_KEY", "").strip()
        if gemini_key:
            key_name = ""
            if backend == "claude":
                key_name = "ANTHROPIC_API_KEY"
            elif backend == "openai":
                key_name = "OPENAI_API_KEY"
            
            if key_name and not os.environ.get(key_name, "").strip():
                backend = "gemini"

    return backend


def _resolve_native_language() -> str:
    """Return the learner's L1 code, defaulting to Korean.

    Guarded so a missing/uninitialized settings DB (e.g. in unit tests) falls
    back to the default rather than raising.
    """
    try:
        from app.db.queries import get_setting
        import config
        return get_setting("native_language", config.DEFAULT_NATIVE_LANGUAGE)
    except Exception:
        return "ko"


def run_analysis(
    transcript: list[dict],
    case_data: dict,
    eval_data: dict,
    self_scores: Optional[dict] = None,
    session_id: Optional[int] = None,
    student_soap: Optional[dict] = None,
    duration_seconds: Optional[int] = None,
) -> dict:
    """Run post-session analysis and return a parsed analysis dict.

    The provider (Claude / Gemini / OpenAI) is chosen by the user's
    ``feedback_backend`` setting — the logic and output schema are identical
    across providers. Raises on failure.

    After a successful call, automatically:
      - computes token cost
      - saves cost data to the sessions table
      - writes a cost_report_*.txt file next to sessions.db
    """
    from app.analysis.analysis_providers import call_analysis

    backend = _resolve_feedback_backend()
    if backend == "demo":
        return MockAnalysisEngine.run(
            transcript, case_data, eval_data, self_scores, session_id, student_soap,
            duration_seconds=duration_seconds,
        )
    native_language = _resolve_native_language()

    from app.analysis.score_domains import is_everyday_case
    everyday = is_everyday_case(case_data)

    # Closed loop with the debrief: promises the student made to the AI tutor
    # are handed to the evaluator, which reports kept/missed per commitment.
    open_commitments: list[dict] = []
    if not everyday:
        try:
            from app.db.queries import get_open_commitments
            open_commitments = get_open_commitments(limit=3)
        except Exception:
            open_commitments = []

    prompt = build_analysis_prompt(
        transcript, case_data, eval_data, self_scores, student_soap,
        native_language=native_language,
        commitments=open_commitments,
    )
    try:
        raw_text, usage = call_analysis(
            backend,
            prompt,
            domain="everyday" if everyday else "clinical",
        )
    except ValueError:
        # Missing API key / SDK — surface the actionable message unchanged.
        raise
    except Exception as exc:
        tb = traceback.format_exc()
        log_event("ERROR", f"{backend} analysis API call failed: {exc}",
                  session_id=session_id, traceback_str=tb)
        raise

    try:
        result = _parse_analysis_json(raw_text)
    except json.JSONDecodeError as exc:
        log_event(
            "ERROR",
            f"Failed to parse {backend} response as JSON: {exc}",
            session_id=session_id,
            traceback_str=raw_text[:2000],
        )
        raise ValueError(f"{backend} returned invalid JSON: {exc}\n\nRaw: {raw_text[:500]}")

    # Compute the self-assessment delta deterministically instead of trusting
    # the model's arithmetic (or its memory to include the section at all).
    # Calibration feedback is only useful if the numbers are exact.
    if self_scores and isinstance(result.get("overall_scores"), dict):
        delta = _compute_self_delta(result["overall_scores"], self_scores)
        if delta:
            result["self_assessment_delta"] = delta

    # Android's shared L1 resolver refines the category before Dashboard, CSV/
    # report, feedback triage, and SRS branch apart.  Do the same once here so
    # every downstream consumer sees one canonical value.
    if isinstance(result.get("corrections"), list):
        from app.analysis.l1_interference_catalog import refine_corrections
        from app.db.queries import get_setting
        try:
            native_language = get_setting("native_language", "ko")
        except Exception:
            # Unit/headless callers may intentionally have no initialized DB;
            # category refinement must never turn a valid analysis into failure.
            native_language = "ko"
        result["corrections"] = refine_corrections(
            result["corrections"], native_language
        )

    # ── Cost tracking ──────────────────────────────────────────────────────
    _record_cost(backend, usage, session_id, transcript, case_data, eval_data, duration_seconds)
    
    if session_id and usage.get("model_used"):
        from app.db.queries import update_session_models
        update_session_models(session_id, analysis_model=usage["model_used"])

    # ── Correction triage pre-fill (UI-27) + SRS ingestion ─────────────────
    # Android `initializeCorrectionDecisions`: high-confidence errors are
    # pre-filled ACCEPTED (and only those reach the SRS/feedback-memory side
    # effects here); everything else starts PENDING, for the learner to
    # decide in the feedback screen's FIX group. Stamping `decision` onto
    # each correction now — not just filtering — is what lets a reopened
    # session restore the same triage state instead of resetting it.
    if session_id and not everyday:
        from app.analysis import correction_triage
        from app.analysis.srs_engine import (
            ingest_corrections, update_after_review, register_absence,
        )
        from app.db.queries import get_setting

        corrections = result.get("corrections") or []
        auto_save = get_setting("correction_auto_save_enabled", "true") == "true"
        locked = bool(result.get("evaluation_locked"))
        decisions = correction_triage.initial_decisions(corrections, auto_save, locked)
        result["corrections"] = correction_triage.persist_decisions_into_corrections(
            corrections, decisions)

        accepted = [c for c in result["corrections"]
                    if c.get("decision") == correction_triage.ACCEPTED]
        for c in accepted:
            correction_triage.remember_correction_decision(c, correction_triage.ACCEPTED)
        present_keys = ingest_corrections(accepted, session_id)
        if case_data.get("id") == "review_corrections":
            update_after_review(
                result.get("checklist_results") or [],
                case_data.get("target_corrections") or [],
            )
        else:
            # Real practice: errors that did NOT recur earn implicit credit.
            register_absence(present_keys, session_id)

    # ── Debrief-commitment verdicts ────────────────────────────────────────
    if open_commitments:
        _record_commitment_results(
            result.get("commitment_results"), open_commitments, session_id
        )

    return result


def _record_commitment_results(
    commitment_results,
    open_commitments: list[dict],
    session_id: Optional[int],
) -> None:
    """Persist per-commitment kept/missed verdicts (non-fatal).

    Only ids that were actually sent to the evaluator are accepted, so a
    hallucinated id can never touch another commitment's streak.
    """
    from app.analysis.commitment_results import planned_checks, valid_ids_of

    checks = planned_checks(commitment_results, valid_ids_of(open_commitments))
    if not checks:
        return
    try:
        from app.db.queries import record_commitment_check
        for cid, result in checks:
            record_commitment_check(cid, result, session_id)
    except Exception:
        pass


def _compute_self_delta(ai_scores: dict, self_scores: dict) -> dict:
    """Per-metric (AI score − self score), tolerant of the fluency-key alias."""
    delta = {}
    for key, ai_val in ai_scores.items():
        try:
            ai_f = float(ai_val)
        except (TypeError, ValueError):
            continue
        self_val = self_scores.get(key)
        if self_val is None and key in ("fluency", "communication_fluency"):
            self_val = self_scores.get(
                "communication_fluency" if key == "fluency" else "fluency"
            )
        if self_val is None:
            continue
        try:
            delta[key] = round(ai_f - float(self_val), 1)
        except (TypeError, ValueError):
            continue
    return delta


def _record_cost(
    backend: str,
    usage: dict,
    session_id: Optional[int],
    transcript: list[dict],
    case_data: dict,
    eval_data: dict,
    duration_seconds: Optional[int] = None,
) -> None:
    """Compute cost, save to DB, and write cost_report txt file."""
    try:
        from app.analysis.cost_tracker import (
            build_report_from_session,
            save_cost_report,
            format_report_text,
        )
        from app.db.queries import get_session, save_cost_data
        import config

        session = get_session(session_id) if session_id else {}
        session_for_report = dict(session or {})
        session_for_report["raw_transcript"] = json.dumps(transcript)
        session_for_report["raw_case_json"] = json.dumps(case_data)
        session_for_report["raw_eval_json"] = json.dumps(eval_data)
        # The session row is not finalized yet, so its duration_seconds is still
        # NULL at this point; use the value passed from the live session so the
        # voice-cost estimate (which is per-second) is not computed against zero.
        if duration_seconds is not None:
            session_for_report["duration_seconds"] = duration_seconds

        report = build_report_from_session(
            session_for_report, analysis_provider=backend, analysis_usage=usage
        )

        # Save report file next to sessions.db
        report_dir = os.path.join(config.BASE_DIR, "db", "cost_reports")
        report_path = save_cost_report(report, report_dir)

        # Persist to DB
        if session_id:
            save_cost_data(
                session_id,
                claude_input=report.claude_input_tokens,
                claude_output=report.claude_output_tokens,
                claude_cached=report.claude_cached_input_tokens,
                claude_cost=report.claude_cost_usd,
                voice_cost=report.voice_cost_usd,
                total_cost=report.total_cost_usd,
                report_path=report_path,
            )

        log_event("INFO",
                  f"Cost report saved: total=${report.total_cost_usd:.6f} → {report_path}",
                  session_id=session_id)
    except Exception as exc:
        # Cost tracking must never crash the main analysis flow
        log_event("WARNING", f"Cost tracking failed (non-fatal): {exc}", session_id=session_id)


class MockAnalysisEngine:
    """Returns hardcoded analysis for dev mode; also writes a mock cost report."""

    @staticmethod
    def run(
        transcript: list[dict],
        case_data: dict,
        eval_data: dict,
        self_scores: Optional[dict] = None,
        session_id: Optional[int] = None,
        student_soap: Optional[dict] = None,
        duration_seconds: Optional[int] = None,
        locked_demo: bool = False,
    ) -> dict:
        from app.analysis.score_domains import is_everyday_case
        everyday = is_everyday_case(case_data)
        if locked_demo:
            # User-facing keyless Demo: do NOT fabricate AI scores/corrections.
            # Return an honest skeleton — the real fluency/intelligibility metrics
            # are attached downstream from the user's actual words, and the
            # feedback window renders the AI-only sections as "unlock with a key".
            result = MockAnalysisEngine._locked_demo_result(
                everyday=everyday,
            )
        else:
            from app.voice.mock_client import MOCK_ANALYSIS_RESULT
            import copy
            result = (
                MockAnalysisEngine._everyday_mock_result()
                if everyday else copy.deepcopy(MOCK_ANALYSIS_RESULT)
            )
            # --dev keeps every feedback surface exercisable without a key: a
            # nursing session gets the `nursing_assessment` object the real
            # analysis contract asks for, so the nursing scorecard card renders
            # with criteria, task statuses and a line upgrade.
            from app.analysis import nursing_track
            if not everyday and nursing_track.is_nursing_case(case_data):
                result["nursing_assessment"] = MockAnalysisEngine._mock_nursing_assessment(
                    case_data, eval_data)
            if self_scores:
                from app.analysis import score_scale
                delta = {}
                for k, v in result.get("overall_scores", {}).items():
                    # 0-100 scale (LOG-32): an unrated dimension reads as the
                    # slider default, as on Android (`values[key] ?: 50f`).
                    self_val = self_scores.get(k, score_scale.SELF_ASSESSMENT_DEFAULT)
                    delta[k] = round(v - self_val, 1)
                result["self_assessment_delta"] = delta

        # Write a mock cost report so the file is always generated in dev mode too
        MockAnalysisEngine._write_mock_cost_report(session_id, transcript, duration_seconds)
        return result

    @staticmethod
    def _mock_nursing_assessment(case_data: dict, eval_data: Optional[dict]) -> dict:
        """A plausible ``nursing_assessment`` for developer mode.

        Shaped exactly as :func:`nursing_track.assessment_contract` requests it:
        OET bands for an OET role-play, 0-100 scores per rubric metric
        otherwise, and one status per brief task in the brief's own order.
        """
        from app.analysis import nursing_track
        if nursing_track.framework_of(case_data) == nursing_track.FRAMEWORK_OET:
            linguistic = dict(zip((k for k, _ in nursing_track.OET_LINGUISTIC), (5, 4, 5, 4)))
            clinical = dict(zip((k for k, _ in nursing_track.OET_CLINICAL), (2, 2, 3, 2, 2)))
            criteria = {
                key: {"band": band, "evidence": "Mock evidence for developer mode."}
                for key, band in {**linguistic, **clinical}.items()
            }
        else:
            metrics = (eval_data or {}).get("metrics")
            keys = list(metrics) if isinstance(metrics, dict) else []
            criteria = {
                key: {"score": 82 - 6 * (index % 3),
                      "evidence": "Mock evidence for developer mode."}
                for index, key in enumerate(keys)
            }
        statuses = ("done", "done", "partial")
        task_items = [
            {"item": task, "status": statuses[index % len(statuses)],
             "evidence": ("" if statuses[index % len(statuses)] == "done"
                          else "Mentioned, but not completed clearly.")}
            for index, task in enumerate(nursing_track.must_include(case_data))
        ]
        return {
            "criteria": criteria,
            "task_items": task_items,
            "safety_flags": [],
            "line_upgrades": [{
                "original": "I think maybe you should come.",
                "better": "I am concerned about this patient and I need you to review them now.",
                "why": "States the concern and the request plainly.",
            }],
        }

    @staticmethod
    def _everyday_mock_result() -> dict:
        """Domain-correct populated result for developer-mode Survival/Lounge."""
        return {
            "overall_scores": {
                "naturalness": 75.0,
                "interaction": 70.0,
                "comprehension_repair": 70.0,
                "fluency": 65.0,
            },
            "checklist_results": [],
            "corrections": [{
                "turn_index": 1,
                "original": "I want this one.",
                "corrected": "I'll go with this one, thanks.",
                "explanation": "This is a natural, polite choice in an everyday interaction.",
                "category": "register",
            }],
            "anki_cards": [{
                "front": "Choose something naturally",
                "back": "I'll go with this one, thanks.",
                "tags": ["everyday-english", "interaction"],
            }],
            "soap_note": None,
            "summary_feedback": (
                "You completed the everyday interaction clearly. Practise one shorter, "
                "more natural version, then reuse it in a different real-life scene."
            ),
        }

    @staticmethod
    def _locked_demo_result(everyday: bool = False) -> dict:
        """Honest analysis skeleton for the keyless Demo.

        Empty AI sections (scores/checklist/corrections/SOAP/anki/shadowing) are
        intentional: the feedback window detects ``_demo`` and shows an
        unlock-with-your-key panel for each instead of misleading "great work!"
        empty states. ``fluency_metrics`` and ``intelligibility`` are added later
        by the caller from the user's real transcript."""
        from app.i18n import t
        return {
            "_demo": True,
            "overall_scores": {},
            "checklist_results": [],
            "soap_note": None,
            "corrections": [],
            "anki_cards": [],
            "shadowing_items": [],
            "summary_feedback": (
                t(
                    "demo.summary_everyday",
                    "This was the free typed demo. Fluency and Intelligibility are real "
                    "offline analysis of your words. A free Gemini key unlocks live voice, "
                    "everyday speaking feedback, pronunciation coaching, and natural "
                    "listen-and-repeat alternatives.",
                )
                if everyday else
                t(
                    "demo.summary",
                    "This was the free demo: a scripted patient, your typed replies, and "
                    "REAL offline analysis of the words you wrote — open the Fluency and "
                    "Intelligibility tabs to see it. The locked tabs (AI clinical scoring, "
                    "targeted corrections, a SOAP note, and senior-attending rephrasings) "
                    "run on your own voice once you add a free Gemini key. The full app is "
                    "far more capable than this preview.",
                )
            ),
        }

    @staticmethod
    def _write_mock_cost_report(
        session_id: Optional[int],
        transcript: list[dict],
        duration_seconds: Optional[int] = None,
    ) -> None:
        try:
            from app.analysis.cost_tracker import (
                SessionCostReport, format_report_text, save_cost_report
            )
            from app.db.queries import get_session, save_cost_data
            import config

            session = get_session(session_id) if session_id else {}
            report = SessionCostReport(
                session_id=session_id,
                created_at=(session or {}).get("created_at", ""),
                mode=(session or {}).get("mode", "encounter"),
                case_name=(session or {}).get("case_name", "mock"),
                voice_backend="mock",
                duration_seconds=duration_seconds or (session or {}).get("duration_seconds") or 60,
                claude_input_tokens=0,
                claude_output_tokens=0,
                claude_cached_input_tokens=0,
                claude_cost_usd=0.0,
                voice_cost_usd=0.0,
                total_cost_usd=0.0,
                notes=["DEV MODE — mock session, no actual API calls made. Cost = $0.00"],
            )
            report_dir = os.path.join(config.BASE_DIR, "db", "cost_reports")
            report_path = save_cost_report(report, report_dir)

            if session_id:
                save_cost_data(session_id, 0, 0, 0, 0.0, 0.0, 0.0, report_path)
        except Exception:
            pass
