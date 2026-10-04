"""Parity ledger completeness gate.

Verifies that every Kotlin source file in the Android repo is accounted for in
docs/parity/PARITY_LEDGER.md's coverage table (Appendix A).  This is the
mechanical guarantee behind the ledger's "no feature is missing" claim: if a new
.kt file appears on the Android side, this check fails until the ledger gains a
row for it.

Usage:
    python tools/parity_check_coverage.py            # report
    python tools/parity_check_coverage.py --strict   # exit 1 on any gap
"""
from __future__ import annotations

import argparse
import os
import re
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
DESKTOP_ROOT = os.path.dirname(HERE)
WORKSPACE = os.path.dirname(DESKTOP_ROOT)

LEDGER = os.path.join(DESKTOP_ROOT, "docs", "parity", "PARITY_LEDGER.md")
ANDROID_SRC = os.path.join(
    WORKSPACE,
    "Medvoicetrainer-android-app-version",
    "app", "src", "main", "java", "com", "example", "medvoicetrainer",
)

# Rows in Appendix A look like:  | `voice/AudioIO.kt` | LOG-29 |
ROW = re.compile(r"^\|\s*`([^`]+\.kt)`\s*\|\s*([A-Z]+-\d+)\s*\|\s*$")
# Item headers/rows elsewhere in the ledger define the valid item IDs.
ITEM_ID = re.compile(r"\b((?:CON|LOG|UI|INF)-\d{2})\b")


def android_files() -> set[str]:
    found = set()
    for dirpath, _dirs, files in os.walk(ANDROID_SRC):
        for name in files:
            if name.endswith(".kt"):
                rel = os.path.relpath(os.path.join(dirpath, name), ANDROID_SRC)
                found.add(rel.replace(os.sep, "/"))
    return found


def ledger_coverage(text: str) -> dict[str, str]:
    return {m.group(1): m.group(2) for m in (ROW.match(line) for line in text.splitlines()) if m}


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--strict", action="store_true", help="exit 1 on any gap")
    args = parser.parse_args()

    if not os.path.isdir(ANDROID_SRC):
        print(f"ERROR: Android source tree not found at {ANDROID_SRC}", file=sys.stderr)
        return 2
    if not os.path.isfile(LEDGER):
        print(f"ERROR: ledger not found at {LEDGER}", file=sys.stderr)
        return 2

    text = open(LEDGER, encoding="utf-8").read()
    covered = ledger_coverage(text)
    actual = android_files()
    declared_items = set(ITEM_ID.findall(text))

    uncovered = sorted(actual - set(covered))
    stale = sorted(set(covered) - actual)
    unknown_items = sorted({v for v in covered.values() if v not in declared_items})

    print(f"Android .kt files      : {len(actual)}")
    print(f"Ledger coverage rows   : {len(covered)}")
    print(f"Uncovered (need a row) : {len(uncovered)}")
    print(f"Stale rows (file gone) : {len(stale)}")
    print(f"Rows citing unknown ID : {len(unknown_items)}")

    for label, items in (
        ("UNCOVERED - add a ledger row for each", uncovered),
        ("STALE - file no longer exists in Android", stale),
        ("UNKNOWN ITEM ID - not defined anywhere in the ledger", unknown_items),
    ):
        if items:
            print(f"\n{label}:")
            for item in items:
                print(f"  {item}")

    ok = not (uncovered or stale or unknown_items)
    print("\nRESULT:", "PASS - 100% coverage" if ok else "FAIL")
    return 0 if ok or not args.strict else 1


if __name__ == "__main__":
    raise SystemExit(main())
