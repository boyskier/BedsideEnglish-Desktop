"""Content parity gate: desktop `data/` vs. upstream Android `data/`.

Ledger item CON-00. This is the "definition of done" for the whole CONTENT
layer -- every CON item's completion condition is a `--strict` run of this
script over one `--only` slice.

Four checks:

  1. missing   -- authored upstream, absent from the mirror
  2. differ    -- present in both, contents disagree
  3. extra     -- in the mirror but not upstream (excluding runtime caches)
  4. schema    -- case JSON keys the desktop registry does not know
                  (`app/case_schema.py`)

Check 4 is the one that catches silent feature loss: a mirrored case can be
byte-identical and still carry a field no desktop code reads. Those fields are
registered as PENDING with the ledger item that will consume them, so the gate
distinguishes "known but not built yet" from "nobody noticed this exists".

Usage:
    python tools/parity_check_content.py --report
    python tools/parity_check_content.py --strict
    python tools/parity_check_content.py --strict --only cases
    python tools/parity_check_content.py --report --show-pending
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from app import case_schema  # noqa: E402
from tools import content_manifest as cm  # noqa: E402


def digest(path: str) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 16), b""):
            h.update(chunk)
    return h.hexdigest()


def compare_trees(group: str) -> tuple[list[str], list[str], list[str]]:
    """Return (missing, differ, extra) as sorted data-relative paths."""
    upstream = {r for r in cm.walk_content(cm.UPSTREAM_DATA) if cm.in_group(r, group)}
    mirror = {r for r in cm.walk_content(cm.MIRROR_DATA) if cm.in_group(r, group)}

    missing = sorted(upstream - mirror)
    extra = sorted(mirror - upstream)
    differ = sorted(
        rel for rel in (upstream & mirror)
        if digest(os.path.join(cm.UPSTREAM_DATA, *rel.split("/")))
        != digest(os.path.join(cm.MIRROR_DATA, *rel.split("/")))
    )
    return missing, differ, extra


def audit_case_schema(root: str) -> tuple[dict[str, list[str]], dict[str, int], int]:
    """Validate every case JSON under `root/cases`.

    Returns (problems by file, PENDING field usage counts, cases scanned).
    """
    problems: dict[str, list[str]] = {}
    pending_counts: dict[str, int] = {}
    scanned = 0
    cases_dir = os.path.join(root, "cases")
    if not os.path.isdir(cases_dir):
        return problems, pending_counts, scanned

    for rel in sorted(cm.walk_content(root)):
        if not rel.startswith("cases/") or not rel.endswith(".json"):
            continue
        path = os.path.join(root, *rel.split("/"))
        try:
            case = json.load(open(path, encoding="utf-8"))
        except (OSError, ValueError) as exc:
            problems[rel] = [f"unreadable: {exc}"]
            continue
        if not isinstance(case, dict):
            problems[rel] = [f"expected a JSON object, got {type(case).__name__}"]
            continue
        scanned += 1
        found = case_schema.validate_case(case)
        if found:
            problems[rel] = found
        for name in case_schema.pending_fields(case):
            pending_counts[name] = pending_counts.get(name, 0) + 1
    return problems, pending_counts, scanned


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--strict", action="store_true", help="exit 1 on any gap")
    parser.add_argument("--report", action="store_true", help="print the report (always exit 0)")
    parser.add_argument("--only", default="all", metavar="GROUP",
                        help="restrict to one slice: " + ", ".join(cm.group_names()))
    parser.add_argument("--show-pending", action="store_true",
                        help="list registered-but-unconsumed fields and their ledger items")
    parser.add_argument("--limit", type=int, default=15,
                        help="how many paths to print per category (0 = all)")
    args = parser.parse_args()

    if not os.path.isdir(cm.UPSTREAM_DATA):
        print(f"ERROR: upstream content not found at {cm.UPSTREAM_DATA}", file=sys.stderr)
        return 2
    if args.only not in cm.group_names():
        print(f"ERROR: unknown group {args.only!r}; choose from {', '.join(cm.group_names())}",
              file=sys.stderr)
        return 2

    schema_only = args.only == cm.SCHEMA_GROUP
    if schema_only:
        missing = differ = extra = []
    else:
        missing, differ, extra = compare_trees(args.only)

    run_schema = schema_only or args.only in ("all", "cases", "follow_up", "team_communication")
    if run_schema:
        problems, pending_counts, scanned = audit_case_schema(cm.MIRROR_DATA)
    else:
        problems, pending_counts, scanned = {}, {}, 0

    print(f"slice                  : {args.only}")
    if not schema_only:
        print(f"upstream-only (missing): {len(missing)}")
        print(f"present but differing  : {len(differ)}")
        print(f"mirror-only (extra)    : {len(extra)}")
    if run_schema:
        print(f"cases scanned (mirror) : {scanned}")
        print(f"cases with schema fault: {len(problems)}")
        print(f"pending-field kinds    : {len(pending_counts)}")

    def show(label: str, items: list[str]) -> None:
        if not items:
            return
        shown = items if args.limit == 0 else items[:args.limit]
        print(f"\n{label} ({len(items)}):")
        for item in shown:
            print(f"  {item}")
        if len(shown) < len(items):
            print(f"  ... and {len(items) - len(shown)} more (--limit 0 to see all)")

    show("MISSING - run tools/sync_content.py --apply", missing)
    show("DIFFER - mirror has drifted from upstream", differ)
    show("EXTRA - present only in the desktop mirror", extra)

    if problems:
        items = [f"{rel}: {'; '.join(faults)}" for rel, faults in sorted(problems.items())]
        show("SCHEMA - register the field in app/case_schema.py", items)

    if args.show_pending and pending_counts:
        print("\nPENDING fields (mirrored and validated, not yet consumed):")
        for name, count in sorted(pending_counts.items(), key=lambda kv: -kv[1]):
            note = case_schema.FIELDS_BY_NAME[name].note or "-"
            print(f"  {name:24} {count:5} cases   {note}")

    ok = not (missing or differ or extra or problems)
    print("\nRESULT:", "PASS" if ok else "FAIL")
    if args.report:
        return 0
    return 0 if ok or not args.strict else 1


if __name__ == "__main__":
    raise SystemExit(main())
