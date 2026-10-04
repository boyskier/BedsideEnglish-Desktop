"""One-way content sync: Android `data/` -> desktop `data/`.

Ledger item CON-01. Android is upstream; the desktop tree is a generated mirror
that is committed as-is so `package_dist.py` and PyInstaller keep working with
no pipeline change.

The copy is one-way by design. A desktop-side edit to mirrored content is a
mistake, not a contribution -- `--apply` overwrites it and `--check` reports it.
Author content in the Android repo.

Runtime caches (`audio/`, `listening_audio_cache/`, `custom/`) are never touched;
they are the learner's own files and are already gitignored.

Usage:
    python tools/sync_content.py                     # dry run, full tree
    python tools/sync_content.py --only cases        # dry run, one slice
    python tools/sync_content.py --apply             # perform the copy
    python tools/sync_content.py --apply --prune     # also delete mirror-only files
"""
from __future__ import annotations

import argparse
import filecmp
import os
import shutil
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from tools import content_manifest as cm  # noqa: E402


def plan(group: str) -> tuple[list[str], list[str], list[str]]:
    """Return (to_add, to_update, mirror_only) as data-relative paths."""
    upstream = {r for r in cm.walk_content(cm.UPSTREAM_DATA) if cm.in_group(r, group)}
    mirror = {r for r in cm.walk_content(cm.MIRROR_DATA) if cm.in_group(r, group)}

    to_add = sorted(upstream - mirror)
    mirror_only = sorted(mirror - upstream)
    to_update = sorted(
        rel for rel in (upstream & mirror)
        if not filecmp.cmp(os.path.join(cm.UPSTREAM_DATA, *rel.split("/")),
                           os.path.join(cm.MIRROR_DATA, *rel.split("/")),
                           shallow=False)
    )
    return to_add, to_update, mirror_only


def copy_one(rel: str) -> None:
    src = os.path.join(cm.UPSTREAM_DATA, *rel.split("/"))
    dst = os.path.join(cm.MIRROR_DATA, *rel.split("/"))
    os.makedirs(os.path.dirname(dst), exist_ok=True)
    shutil.copy2(src, dst)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--apply", action="store_true",
                        help="perform the copy (default is a dry run)")
    parser.add_argument("--prune", action="store_true",
                        help="with --apply, delete mirror-only files")
    parser.add_argument("--only", default="all", metavar="GROUP",
                        help="restrict to one slice: " + ", ".join(cm.group_names()))
    parser.add_argument("--limit", type=int, default=10,
                        help="how many paths to print per category (0 = all)")
    args = parser.parse_args()

    if not os.path.isdir(cm.UPSTREAM_DATA):
        print(f"ERROR: upstream content not found at {cm.UPSTREAM_DATA}\n"
              f"       Expected the Android repo beside this one.", file=sys.stderr)
        return 2
    if args.only == cm.SCHEMA_GROUP or args.only not in cm.group_names():
        print(f"ERROR: unknown group {args.only!r}; choose from "
              f"{', '.join(g for g in cm.group_names() if g != cm.SCHEMA_GROUP)}",
              file=sys.stderr)
        return 2

    to_add, to_update, mirror_only = plan(args.only)

    print(f"slice        : {args.only}")
    print(f"mode         : {'APPLY' if args.apply else 'DRY RUN'}")
    print(f"to add       : {len(to_add)}")
    print(f"to update    : {len(to_update)}")
    print(f"mirror-only  : {len(mirror_only)}"
          + ("  (will be deleted)" if args.apply and args.prune else "  (left alone)"))

    def show(label: str, items: list[str]) -> None:
        if not items:
            return
        shown = items if args.limit == 0 else items[:args.limit]
        print(f"\n{label}:")
        for item in shown:
            print(f"  {item}")
        if len(shown) < len(items):
            print(f"  ... and {len(items) - len(shown)} more")

    show("ADD", to_add)
    show("UPDATE", to_update)
    show("MIRROR-ONLY", mirror_only)

    if not args.apply:
        print("\nDry run only. Re-run with --apply to copy.")
        return 0

    for rel in to_add + to_update:
        copy_one(rel)
    deleted = 0
    if args.prune:
        for rel in mirror_only:
            os.remove(os.path.join(cm.MIRROR_DATA, *rel.split("/")))
            deleted += 1
        # Drop directories the prune emptied, deepest first.
        for dirpath, _dirs, _files in sorted(os.walk(cm.MIRROR_DATA), reverse=True):
            if dirpath != cm.MIRROR_DATA and not os.listdir(dirpath):
                os.rmdir(dirpath)

    print(f"\nCopied {len(to_add) + len(to_update)} file(s); deleted {deleted}.")
    print("Now run: python tools/parity_check_content.py --strict"
          + (f" --only {args.only}" if args.only != "all" else ""))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
