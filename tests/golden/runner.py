"""Golden-vector runner (Python side) — ledger item LOG-00.

Mirrors Kotlin's `GoldenRunner`: load `<module>.golden.json`, dispatch each
recorded call to the desktop port, canonicalize the result, and compare against
the frozen `output_canon`.

A dispatch function receives `(fn, args)` and returns the port's raw result;
projections are applied here, exactly as on the Kotlin side, so both languages
reduce the same rich object to the same comparable shape.
"""
from __future__ import annotations

import json
import os
from typing import Any, Callable

from tests.golden import provenance
from tests.golden.canon import RAISES, canon

HISTORICAL_VECTORS_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'vectors')
VECTORS_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'android-20261026')

Dispatch = Callable[[str, dict], Any]


class GoldenMismatch(AssertionError):
    pass


def load_module(module: str) -> dict:
    path = os.path.join(VECTORS_DIR, f"{module}.golden.json")
    if not os.path.exists(path):
        raise FileNotFoundError(
            f"golden vectors not found: {path}\n"
            f"Run: python tools/golden_from_kotlin/sync_vectors.py --apply"
        )
    with open(path, encoding="utf-8") as handle:
        return json.load(handle)


def available_modules() -> list[str]:
    if not os.path.isdir(VECTORS_DIR):
        return []
    return sorted(
        name[: -len(".golden.json")]
        for name in os.listdir(VECTORS_DIR)
        if name.endswith(".golden.json")
    )


def _project(name: str, result: Any) -> Any:
    """Mirror of GoldenRunner.project — must match the Kotlin side exactly."""
    if not name:
        return result
    if name == "ids":
        return [item.get("id") if isinstance(item, dict) else item for item in result]
    if name == "guided_summary":
        steps = [
            {"key": s.get("key"), "completed": s.get("completed"), "status": s.get("status")}
            for s in result["steps"]
        ]
        next_step = result.get("next_step")
        return {
            "completed": result.get("completed"),
            "total": result.get("total"),
            "percentage": result.get("percentage"),
            "steps": steps,
            "next_step": next_step.get("key") if isinstance(next_step, dict) else None,
        }
    if name == "mistake_genome":
        projected = dict(result)
        projected["stubborn_items"] = [
            item.get("key") if isinstance(item, dict) else item
            for item in projected["stubborn_items"]
        ]
        return projected
    raise ValueError(f"unknown projection: {name}")


def run(module: str, dispatch: Dispatch) -> None:
    """Assert every recorded call reproduces its frozen output.

    Raises GoldenMismatch listing every failing case, rather than stopping at
    the first: when a port drifts it usually drifts across many vectors at once,
    and the shape of the whole failure is the diagnostic.
    """
    root = load_module(module)
    cases = root["cases"]
    failures: list[str] = []
    skipped: list[str] = []
    legacy = 0

    for case in cases:
        case_id = case["id"]
        fn = case["fn"]
        args = case["args"]
        expected = case["output_canon"]
        if provenance.is_legacy(module, fn):
            # Matching this would mean reproducing a formula Android has already
            # replaced. See tests/golden/provenance.py.
            legacy += 1
            continue
        # The fresh source-verified JVM capture already contains current outputs.
        # Historical exceptions must never weaken this baseline.
        diverged = None
        if diverged is not None:
            # Kotlin HEAD changed this on purpose after the vector was captured;
            # the port is held to HEAD's answer, not the stale one.
            expected = diverged["head_output_canon"]
        reducer = None
        try:
            result = _project(case.get("project", ""), dispatch(fn, args))
            if reducer is not None:
                # Kotlin HEAD changed part of this output on purpose; both sides
                # drop exactly that part and the rest is still compared.
                result = reducer(json.loads(canon(result)))
                expected = canon(reducer(json.loads(expected)))
            actual = canon(result)
        except NotImplementedError as exc:
            skipped.append(f"  [{case_id}] fn={fn}: {exc}")
            continue
        except Exception as exc:  # noqa: BLE001 - a throw is a recordable outcome
            if expected == RAISES:
                continue
            failures.append(
                f"  [{case_id}] fn={fn} THREW {type(exc).__name__}: {exc}\n"
                f"    expected: {expected}"
            )
            continue
        if actual != expected:
            failures.append(
                f"  [{case_id}] fn={fn}\n"
                f"    expected: {expected}\n"
                f"    actual:   {actual}"
            )

    if skipped:
        raise GoldenMismatch(
            f"golden module '{module}': {len(skipped)} case(s) have no desktop port yet.\n"
            + "\n".join(skipped)
        )
    if failures:
        raise GoldenMismatch(
            f"golden mismatch in '{module}' "
            f"({len(failures)}/{len(cases) - legacy} comparable cases failed"
            + (f"; {legacy} legacy case(s) not compared" if legacy else "")
            + "):\n" + "\n".join(failures)
        )
