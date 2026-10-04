"""Bring golden vectors over from the Android repo — ledger LOG-00.

Two sources, with different provenance:

  --from-resources (default)
      `app/src/test/resources/golden/` — the 18 files extracted from the desktop
      Python before the port. They live there because that is where they are
      *proved*: `:app:testDebugUnitTest --tests "*.golden.*"` asserts current
      Kotlin reproduces every `output_canon`. Passing that suite is what makes
      them a description of Kotlin's behaviour rather than a historical
      artefact -- with the documented exceptions in tests/golden/provenance.py.

  --from-export
      `app/build/golden-export/` — written by GoldenExportTest.kt for modules the
      original harness never covered. Kotlin is the spec outright here: the
      vector records what Kotlin does today. Output goes to the build directory
      on purpose, so a generator can never quietly rewrite the expectations its
      own suite asserts against.

Either way the files land in `tests/golden/vectors/` so the desktop suite runs
with no Android checkout present (CI, a fresh clone, the public snapshot repo).

Usage:
    python tools/golden_from_kotlin/sync_vectors.py                    # dry run
    python tools/golden_from_kotlin/sync_vectors.py --apply
    python tools/golden_from_kotlin/sync_vectors.py --from-export --apply
    python tools/golden_from_kotlin/sync_vectors.py --check            # exit 1 on drift
"""
from __future__ import annotations

import argparse
import filecmp
import json
import os
import shutil
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
DESKTOP_ROOT = os.path.dirname(os.path.dirname(HERE))
sys.path.insert(0, DESKTOP_ROOT)

from tools import content_manifest as cm  # noqa: E402

RESOURCE_VECTORS = os.path.join(
    cm.ANDROID_ROOT, "app", "src", "test", "resources", "golden"
)
EXPORT_VECTORS = os.path.join(cm.ANDROID_ROOT, "app", "build", "golden-export")
MIRROR_VECTORS = os.path.join(DESKTOP_ROOT, "tests", "golden", "vectors")


def _names(root: str) -> set[str]:
    if not os.path.isdir(root):
        return set()
    return {n for n in os.listdir(root) if n.endswith(".golden.json")}


def plan(source: str) -> tuple[list[str], list[str], list[str]]:
    """Return (to_add, to_update, mirror_only) for one source directory.

    `mirror_only` is informational: the mirror legitimately holds vectors from
    both sources, so files absent from *this* source are not stale.
    """
    upstream, mirror = _names(source), _names(MIRROR_VECTORS)
    to_add = sorted(upstream - mirror)
    mirror_only = sorted(mirror - upstream)
    to_update = sorted(
        name for name in (upstream & mirror)
        if not filecmp.cmp(os.path.join(source, name),
                           os.path.join(MIRROR_VECTORS, name), shallow=False)
    )
    return to_add, to_update, mirror_only


def summarize() -> list[tuple[str, int, str]]:
    rows = []
    for name in sorted(_names(MIRROR_VECTORS)):
        with open(os.path.join(MIRROR_VECTORS, name), encoding="utf-8") as handle:
            data = json.load(handle)
        rows.append((data.get("module", name), len(data.get("cases", [])),
                     data.get("generated_by", "")))
    return rows


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--apply", action="store_true", help="perform the copy")
    parser.add_argument("--check", action="store_true",
                        help="exit 1 if the mirror has drifted from either source")
    parser.add_argument("--from-export", action="store_true",
                        help="sync GoldenExportTest.kt output instead of the frozen resources")
    args = parser.parse_args()

    sources = [EXPORT_VECTORS] if args.from_export else [RESOURCE_VECTORS]
    if args.check:
        sources = [RESOURCE_VECTORS, EXPORT_VECTORS]

    missing = [s for s in sources if not os.path.isdir(s)]
    if missing and not args.check:
        print(f"ERROR: source not found: {missing[0]}\n"
              + ("       Run the Android exporter first:\n"
                 "       ./gradlew :app:testDebugUnitTest --tests \"*.GoldenExportTest\""
                 if args.from_export else
                 "       Expected the Android repo beside this one."),
              file=sys.stderr)
        return 2

    drifted = False
    for source in sources:
        if not os.path.isdir(source):
            print(f"(skipping absent source {os.path.basename(source)})")
            continue
        to_add, to_update, mirror_only = plan(source)
        label = os.path.basename(source)
        print(f"source     : {label}")
        print(f"  to add   : {len(to_add)}  {to_add if to_add else ''}")
        print(f"  to update: {len(to_update)}  {to_update if to_update else ''}")
        if args.check:
            if to_add or to_update:
                drifted = True
            continue
        if not args.apply:
            continue
        os.makedirs(MIRROR_VECTORS, exist_ok=True)
        for name in to_add + to_update:
            shutil.copy2(os.path.join(source, name), os.path.join(MIRROR_VECTORS, name))
        print(f"  copied   : {len(to_add) + len(to_update)}")

    if args.check:
        print("\nRESULT:", "FAIL - vectors drifted from Android" if drifted else "PASS")
        return 1 if drifted else 0

    if not args.apply:
        print("\nDry run only. Re-run with --apply to copy.")
        return 0

    print()
    for module, count, generated_by in summarize():
        print(f"  {module:26} {count:4} cases   {generated_by}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
