"""Golden-vector coverage report — ledger LOG-00 / LOG-28.

Answers two questions the pass/fail suite cannot:

  1. How much of each module is actually pinned? A module with two vectors is
     barely constrained; LOG-28 asks for at least five.
  2. Which of the 34 modules LOG-28 lists have no vectors at all? Those are the
     ones where "the file exists on both sides" is still the only evidence of
     equivalence -- historically the easiest place to mistake presence for parity.

Usage:
    python tools/golden_from_kotlin/report.py
    python tools/golden_from_kotlin/report.py --strict   # exit 1 below the floor
"""
from __future__ import annotations

import argparse
import collections
import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
DESKTOP_ROOT = os.path.dirname(os.path.dirname(HERE))
sys.path.insert(0, DESKTOP_ROOT)

from tests.golden import provenance  # noqa: E402
from tests.golden.runner import VECTORS_DIR, available_modules, load_module  # noqa: E402

MIN_CASES_PER_MODULE = 5

# The engines LOG-28 flags as ported-then-drifted. Vectors exist for some; the
# rest are listed so the gap is visible rather than implied.
LOG28_MODULES = [
    "analysis_engine", "checkin_prompt", "coach", "daily_mission", "debrief_engine",
    "demo_tour", "diagnostic", "error_dialog", "exam_mode", "feedback_engine",
    "fluency_metrics", "guided_path", "interview_rules", "l1_stats", "learning_roadmap",
    "listening_drill", "listening_queries", "milestones", "mistake_genome",
    "phase_tracker", "presentation_builder", "progress_report", "prompt_builder",
    "review_builder", "score_domains", "shadowing_engine", "srs_engine",
    "survival_composer", "teachback", "telemetry", "tomorrow_toast", "unlock_sheet",
    "vocabulary_tracker", "error_identity",
]


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--strict", action="store_true",
                        help=f"exit 1 if any module has fewer than {MIN_CASES_PER_MODULE} vectors")
    args = parser.parse_args()

    modules = available_modules()
    if not modules:
        print(f"ERROR: no vectors in {VECTORS_DIR}\n"
              f"       Run: python tools/golden_from_kotlin/sync_vectors.py --apply",
              file=sys.stderr)
        return 2

    total_cases = 0
    total_legacy = 0
    thin: list[str] = []

    print(f"{'module':26} {'cases':>6} {'fns':>4} {'legacy':>7}  source")
    print("-" * 88)
    for module in modules:
        data = load_module(module)
        cases = data["cases"]
        fns = collections.Counter(c["fn"] for c in cases)
        legacy = sum(1 for c in cases if provenance.is_legacy(module, c["fn"]))
        total_cases += len(cases)
        total_legacy += legacy
        if len(cases) - legacy < MIN_CASES_PER_MODULE:
            thin.append(module)
        flag = "" if len(cases) - legacy >= MIN_CASES_PER_MODULE else "  <-- thin"
        print(f"{module:26} {len(cases):6} {len(fns):4} {legacy:7}  "
              f"{data.get('python_source', '')}{flag}")

    print("-" * 88)
    print(f"{'TOTAL':26} {total_cases:6} modules={len(modules)} legacy_cases={total_legacy}")

    missing = [m for m in sorted(LOG28_MODULES) if m not in modules]
    pending = [m for m in missing if m not in provenance.NOT_GOLDEN_ELIGIBLE]
    excluded = [m for m in missing if m in provenance.NOT_GOLDEN_ELIGIBLE]

    print(f"\nLOG-28 coverage: {len(modules)} pinned / "
          f"{len(pending)} pending / {len(excluded)} not eligible "
          f"(of {len(LOG28_MODULES)})")
    if pending:
        print("\nPENDING - eligible, vectors not written yet:")
        for name in pending:
            print(f"  {name}")
    if excluded:
        print("\nNOT ELIGIBLE - excluded by design:")
        for name in excluded:
            print(f"  {name:22} {provenance.NOT_GOLDEN_ELIGIBLE[name]}")

    if total_legacy:
        print("\nLegacy vectors (frozen desktop behaviour, NOT Android's current behaviour):")
        for (module, fn), why in provenance.LEGACY_VECTORS.items():
            print(f"  {module}.{fn}\n    {why}")

    if provenance.PREPROCESSED_VECTORS:
        print("\nPreprocessed vectors (Kotlin massages the recorded args before dispatch):")
        for (module, fn), why in provenance.PREPROCESSED_VECTORS.items():
            print(f"  {module}.{fn}\n    {why}")

    ok = not thin
    print("\nRESULT:", "PASS" if ok else f"FAIL - thin modules: {thin}")
    return 0 if ok or not args.strict else 1


if __name__ == "__main__":
    raise SystemExit(main())
