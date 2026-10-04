"""UI-00 gate: every UI ledger item needs a spec card before anyone builds it.

Compose -> tkinter is not a code translation. Handing an implementer the Kotlin
and asking for tkinter produces a pile of widgets in roughly the right order and
none of the decisions. The spec card is the artifact that actually transfers:
information order, action outcomes, empty/loading/error copy, and exits.

The item list is read out of `docs/parity/PARITY_LEDGER.md` rather than restated
here, so a new UI row turns this check red without anyone remembering to update
a second list.

Usage:
    python tools/parity_check_specs.py            # report
    python tools/parity_check_specs.py --strict   # exit 1 when incomplete
    python tools/parity_check_specs.py --json     # machine-readable
"""

from __future__ import annotations

import argparse
import json
import os
import re
import sys

_HERE = os.path.dirname(os.path.abspath(__file__))
_REPO = os.path.dirname(_HERE)

LEDGER = os.path.join(_REPO, "docs", "parity", "PARITY_LEDGER.md")
SPEC_DIR = os.path.join(_REPO, "docs", "parity", "specs")
SCREEN_DIR = os.path.join(_REPO, "docs", "parity", "screens")

# Headings a spec card must carry to be worth anything. A card missing "Empty /
# loading / error" is the one that ships a screen with a blank white rectangle
# where the first-run state should be, which is the single most common gap
# between the two apps today.
REQUIRED_SECTIONS = (
    "목적",
    "진입점",
    "표시 정보",
    "액션",
    "빈/로딩/에러",
    "나가는 전이",
    "Android 근거",
)

# UI-00 is the gate itself; it has no screen of its own.
EXEMPT = {"UI-00"}

_ROW_RE = re.compile(r"^\|\s*\*{0,2}(UI-\d{2})\*{0,2}\s*\|(?P<rest>.*)$", re.MULTILINE)
_HEADING_RE = re.compile(r"^###\s+\*{0,2}(UI-\d{2})\*{0,2}\s*(?P<title>.*)$", re.MULTILINE)


def _clean_title(raw: str) -> str:
    """Ledger titles carry markdown bold and a trailing em-dash gloss."""
    title = raw.replace("**", "").strip()
    title = re.split(r"\s+[—–]\s+", title, maxsplit=1)[0]
    return title.strip(" ·—–-★")


def ledger_ui_items() -> dict[str, str]:
    """-> {UI-ID: short title} for every UI row/heading in the ledger."""
    with open(LEDGER, encoding="utf-8") as fh:
        text = fh.read()

    items: dict[str, str] = {}
    for match in _ROW_RE.finditer(text):
        cells = [c.strip() for c in match.group("rest").split("|")]
        items.setdefault(match.group(1), _clean_title(cells[0] if cells else ""))
    for match in _HEADING_RE.finditer(text):
        items.setdefault(match.group(1), _clean_title(match.group("title")))
    for item in EXEMPT:
        items.pop(item, None)
    return dict(sorted(items.items()))


def _spec_path(item: str) -> str:
    return os.path.join(SPEC_DIR, f"{item}.md")


def _screenshots(item: str) -> list[str]:
    if not os.path.isdir(SCREEN_DIR):
        return []
    return sorted(
        name for name in os.listdir(SCREEN_DIR)
        if name.startswith(item) and name.lower().endswith((".png", ".jpg", ".webp"))
    )


def audit() -> dict:
    items = ledger_ui_items()
    rows = []
    for item, title in items.items():
        path = _spec_path(item)
        has_spec = os.path.isfile(path)
        missing_sections: list[str] = []
        if has_spec:
            with open(path, encoding="utf-8") as fh:
                body = fh.read()
            missing_sections = [s for s in REQUIRED_SECTIONS if s not in body]
        rows.append({
            "id": item,
            "title": title,
            "spec": has_spec,
            "missing_sections": missing_sections,
            "screenshots": _screenshots(item),
        })
    return {"items": rows}


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--strict", action="store_true")
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args()

    result = audit()
    rows = result["items"]
    if args.json:
        print(json.dumps(result, ensure_ascii=False, indent=2))
        return 0

    complete = [r for r in rows if r["spec"] and not r["missing_sections"]]
    no_spec = [r for r in rows if not r["spec"]]
    partial = [r for r in rows if r["spec"] and r["missing_sections"]]
    no_shot = [r for r in rows if not r["screenshots"]]

    print(f"UI items in ledger      : {len(rows)}")
    print(f"Spec cards complete     : {len(complete)}")
    print(f"Spec cards missing      : {len(no_spec)}")
    print(f"Spec cards incomplete   : {len(partial)}")
    print(f"Without any screenshot  : {len(no_shot)}")
    print()

    for row in rows:
        if row["spec"] and not row["missing_sections"]:
            mark = "OK  " if row["screenshots"] else "SPEC"
        elif row["spec"]:
            mark = "PART"
        else:
            mark = "----"
        shots = f"{len(row['screenshots'])} shot(s)" if row["screenshots"] else "no shot"
        print(f"  [{mark}] {row['id']}  {row['title'][:44]:44} {shots}")
        if row["missing_sections"]:
            print(f"         missing sections: {', '.join(row['missing_sections'])}")

    # Screenshots are reported but do not fail --strict: capturing them needs an
    # emulator or device, which no CI runner here has. Tracked, not silently
    # dropped - see docs/parity/screens/README.md.
    failed = bool(no_spec or partial)
    print(f"\nRESULT: {'FAIL' if failed else 'PASS'}"
          f"  (screenshots: {len(rows) - len(no_shot)}/{len(rows)}, advisory)")
    return 1 if (failed and args.strict) else 0


if __name__ == "__main__":
    raise SystemExit(main())
