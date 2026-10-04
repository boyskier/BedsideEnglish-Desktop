"""LOG-04 turn wiring — session-level orchestration of the pronunciation pass.

Port of the pronunciation half of Android `ui/MainViewModel.kt`:
`scheduleLearnerAudioCapture` (the spool producer), `runPronunciationAnalysis`
(route choice + shared budget), and the `qualityAwareEval` / `calibratedEval`
merge that folds the result back into the evaluation.

Why this lives outside :mod:`app.ui.session_base`: everything here is decidable
from a transcript, a dict of spooled files, and two credentials — no Tk, no
audio device, no session object. That is what makes the completion condition a
plain unit test rather than a manual run.

The engine itself (blind pass, diagnostic pass, Azure evidence) is
:mod:`app.analysis.pronunciation_lab`; this module only decides *which* entry
point runs, over *which* turns, and what happens to the answer.
"""
from __future__ import annotations

import os
import time
from typing import Any, Callable, Mapping, Sequence

from app.analysis import pronunciation_evidence_policy
from app.analysis.pronunciation_lab import (
    DEFAULT_GEMINI_ANALYSIS_MODEL,
    PronunciationAnalysisResult,
    PronunciationAudioSource,
    PronunciationTimeBudget,
    analyze_pronunciation_segments_detailed,
    analyze_pronunciation_segments_with_azure_detailed,
)

#: Android `PRONUNCIATION_ANALYSIS_BUDGET_MS`. One budget covers the Azure route
#: *and* its Gemini fallback, so a failing supplementary signal can never hold
#: the feedback window for two full provider chains.
PRONUNCIATION_ANALYSIS_BUDGET_MS = 45_000

#: How many distinct skip reasons the learner-facing note names. Android takes 2.
_MAX_QUALITY_REASONS = 2


def build_sources(
    turn_files: Mapping[int, str],
    transcript: Sequence[Mapping[str, Any]],
    *,
    exists: Callable[[str], bool] | None = None,
    size_of: Callable[[str], int] | None = None,
    read_bytes: Callable[[str], bytes] | None = None,
) -> list[PronunciationAudioSource]:
    """Pair each spooled turn file with the transcript turn it belongs to.

    A file with no learner text at its index is dropped rather than sent: the
    engine's whole design is comparing what was *heard* against what was
    *intended*, and there is no intended text for a turn the transcript does not
    have. Same rule as Android's `mapNotNull` over `pronunciationFiles`.

    The three IO callables are injectable so the mapping rules can be tested
    without writing WAV files.
    """
    file_exists = exists or os.path.isfile
    file_size = size_of or os.path.getsize
    load = read_bytes or _read_file

    sources: list[PronunciationAudioSource] = []
    for turn_index in sorted(turn_files):
        path = turn_files[turn_index]
        if not path or not file_exists(path):
            continue
        if turn_index < 0 or turn_index >= len(transcript):
            continue
        turn = transcript[turn_index]
        if turn.get("role") != "user":
            continue
        text = "" if turn.get("text") is None else str(turn.get("text")).strip()
        if not text:
            continue
        try:
            byte_size = min(int(file_size(path)), 2_147_483_647)
        except OSError:
            continue
        sources.append(PronunciationAudioSource(
            turn_index=turn_index,
            transcript_text=text,
            byte_size=byte_size,
            load_audio=lambda captured=path: load(captured),
        ))
    return sources


def run_pronunciation_analysis(
    sources: Sequence[PronunciationAudioSource],
    *,
    domain: str = "clinical",
    l1_lang: str = "ko",
    azure_key: str = "",
    azure_region: str = "",
    gemini_key: str = "",
    gemini_model: str = DEFAULT_GEMINI_ANALYSIS_MODEL,
    explanation_language: str = "",
    budget_ms: int = PRONUNCIATION_ANALYSIS_BUDGET_MS,
    clock: Callable[[], float] = time.monotonic,
) -> PronunciationAnalysisResult:
    """Azure first when its credentials exist, Gemini otherwise — one budget for both.

    An Azure run that produced **no blind observations** is discarded and the
    Gemini route runs on the remaining budget. That is the same test Android
    applies (`takeIf { it.blindObservations.isNotEmpty() }`) and it matters: a
    recognizer that returned nothing has not established that the learner was
    understood, so falling through is not a downgrade, it is the only honest
    reading left.

    Always returns a result — empty when nothing came back — so the caller's
    merge path is identical whether the pass succeeded, partly succeeded, or
    failed outright.
    """
    empty = PronunciationAnalysisResult()
    if not sources:
        return empty
    budget = PronunciationTimeBudget(budget_ms, clock=clock)

    try:
        azure_result = None
        if (azure_key or "").strip() and (azure_region or "").strip():
            try:
                azure_result = analyze_pronunciation_segments_with_azure_detailed(
                    azure_key=azure_key,
                    azure_region=azure_region,
                    sources=sources,
                    l1_lang=l1_lang,
                    domain=domain,
                    gemini_api_key=gemini_key,
                    gemini_model=gemini_model,
                    explanation_language=explanation_language,
                    _budget=budget,
                )
            except Exception:
                azure_result = None
            if azure_result is not None and not azure_result.blind_observations:
                azure_result = None
        if azure_result is not None:
            return azure_result
        if not (gemini_key or "").strip():
            return empty
        return analyze_pronunciation_segments_detailed(
            api_key=gemini_key,
            sources=sources,
            l1_lang=l1_lang,
            domain=domain,
            model=gemini_model,
            explanation_language=explanation_language,
            _budget=budget,
        )
    except Exception:
        return empty


def quality_note(warnings: Mapping[int, str]) -> str:
    """The learner-facing line explaining turns the on-device gate refused.

    Silence here would be the worst option: the learner spoke, saw no
    pronunciation findings, and would reasonably conclude their pronunciation
    was fine. Naming the count and up to two distinct reasons keeps "we did not
    look" from reading as "we looked and found nothing".
    """
    if not warnings:
        return ""
    reasons: list[str] = []
    for reason in warnings.values():
        text = (reason or "").strip()
        if text and text not in reasons:
            reasons.append(text)
        if len(reasons) >= _MAX_QUALITY_REASONS:
            break
    joined = " ".join(reasons)
    note = (
        f"Pronunciation note: {len(warnings)} learner turn(s) were skipped by the "
        f"on-device audio-quality check."
    )
    return f"{note} {joined}" if joined else note


def correction_dicts(analysis: PronunciationAnalysisResult) -> list[dict[str, Any]]:
    """Engine findings in the stored-correction shape the SRS layer reads.

    `category` carries the pattern (`pronunciation:vowel_length`) rather than a
    bare `"pronunciation"`, because that string is what the error tracker groups
    on — collapsing every finding into one bucket would hide the only thing a
    learner can act on. `decision` starts `pending`: an audio finding is a claim
    about what a microphone captured, and UI-27's triage is what settles it.
    """
    items: list[dict[str, Any]] = []
    for correction in analysis.corrections:
        category = f"pronunciation:{correction.pattern}"
        item: dict[str, Any] = {
            "original": correction.original,
            "corrected": correction.corrected,
            "explanation": correction.explanation,
            "category": category,
            "feedback_type": "error",
            "confidence": correction.confidence,
            "evidence_source": "audio",
            "pattern_id": pronunciation_evidence_policy.evidence_key(
                category, correction.corrected
            ),
            "decision": "pending",
        }
        if correction.start_ms is not None:
            item["start_ms"] = correction.start_ms
        if correction.end_ms is not None:
            item["end_ms"] = correction.end_ms
        if correction.turn_index is not None:
            item["turn_index"] = correction.turn_index
        items.append(item)
    return items


def merge_into_result(
    result: dict[str, Any],
    analysis: PronunciationAnalysisResult | None,
    warnings: Mapping[int, str] | None = None,
) -> dict[str, Any]:
    """Fold the pass into the evaluation dict, in place.

    Three things land, in Android's order: the quality note on the summary, the
    acoustic block merged **over** the transcript-derived intelligibility
    metrics, and the findings appended to `corrections`. The acoustic block wins
    on key collisions because it was measured from audio while the other side
    was inferred from text.
    """
    note = quality_note(warnings or {})
    if note:
        summary = str(result.get("summary_feedback") or "")
        result["summary_feedback"] = f"{summary}\n\n{note}" if summary else note

    if analysis is None:
        return result

    acoustic = analysis.acoustic_metrics()
    if acoustic:
        metrics = dict(result.get("intelligibility") or {})
        metrics.update(acoustic)
        result["intelligibility"] = metrics

    findings = correction_dicts(analysis)
    if findings:
        result["corrections"] = list(result.get("corrections") or []) + findings
    return result


def _read_file(path: str) -> bytes:
    with open(path, "rb") as handle:
        return handle.read()


__all__ = [
    "PRONUNCIATION_ANALYSIS_BUDGET_MS",
    "build_sources",
    "correction_dicts",
    "merge_into_result",
    "quality_note",
    "run_pronunciation_analysis",
]
