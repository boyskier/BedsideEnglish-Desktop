"""INF-01 gate: compare the desktop SQLite schema against Android's Room entities.

Android `db/Entities.kt` is the source of truth. Room derives column names from
the Kotlin property names, so the expected desktop schema is a mechanical
snake_case projection of every `@Entity` data class.

Deliberately parses the Kotlin rather than restating the column list here: a
hand-copied list goes stale silently, which is the exact failure this ledger
exists to prevent. A new field in Entities.kt turns this check red on the next
run.

Usage:
    python tools/parity_check_schema.py            # report
    python tools/parity_check_schema.py --strict   # exit 1 if anything is missing
"""

from __future__ import annotations

import argparse
import os
import re
import sqlite3
import sys
import tempfile

_HERE = os.path.dirname(os.path.abspath(__file__))
_REPO = os.path.dirname(_HERE)
if _REPO not in sys.path:
    sys.path.insert(0, _REPO)

ANDROID_ENTITIES = os.path.join(
    os.path.dirname(_REPO),
    "Medvoicetrainer-android-app-version",
    "app", "src", "main", "java", "com", "example", "medvoicetrainer",
    "db", "Entities.kt",
)

# Columns that exist on the desktop only, with the reason they are not drift.
# Anything not listed here shows up as an unexplained extra.
DESKTOP_ONLY = {
    ("sessions", "avg_response_gap_seconds"):
        "Desktop-only fluency probe (Task B). Android never shipped it; "
        "dropping it would lose existing rows' data.",
}

_ENTITY_RE = re.compile(
    r'@Entity\s*\((?P<args>.*?)\)\s*(?:data\s+)?class\s+\w+\s*\((?P<body>.*?)\n\)',
    re.DOTALL,
)
_TABLE_RE = re.compile(r'tableName\s*=\s*"(?P<name>[^"]+)"')
_FIELD_RE = re.compile(r'^\s*(?:@\w+(?:\([^)]*\))?\s*)*val\s+(?P<name>\w+)\s*:\s*(?P<type>[\w<>, ]+?)(?:\s*\?)?\s*(?:=|,|$)')

_KOTLIN_TO_SQLITE = {
    "Int": "INTEGER",
    "Long": "INTEGER",
    "Boolean": "INTEGER",
    "Double": "REAL",
    "Float": "REAL",
    "String": "TEXT",
}


def _snake(name: str) -> str:
    return re.sub(r"(?<!^)(?=[A-Z])", "_", name).lower()


def _strip_comments(text: str) -> str:
    text = re.sub(r"/\*.*?\*/", "", text, flags=re.DOTALL)
    return re.sub(r"//[^\n]*", "", text)


def parse_android_entities(path: str) -> dict[str, dict[str, str]]:
    """-> {table_name: {column_name: sqlite_type}} from Room @Entity classes."""
    with open(path, encoding="utf-8") as fh:
        source = _strip_comments(fh.read())

    tables: dict[str, dict[str, str]] = {}
    for match in _ENTITY_RE.finditer(source):
        table_match = _TABLE_RE.search(match.group("args"))
        if not table_match:
            continue
        columns: dict[str, str] = {}
        for line in match.group("body").splitlines():
            field = _FIELD_RE.match(line)
            if not field:
                continue
            kotlin_type = field.group("type").strip()
            columns[_snake(field.group("name"))] = _KOTLIN_TO_SQLITE.get(
                kotlin_type, "TEXT"
            )
        if columns:
            tables[table_match.group("name")] = columns
    return tables


def read_desktop_schema() -> dict[str, dict[str, str]]:
    """Initialise a throwaway DB through the real init path and read it back.

    Reading the live sessions.db would report whatever that file happens to
    contain; running init_db() reports what a fresh install actually creates,
    which is the thing the migration has to get right.
    """
    import config

    with tempfile.TemporaryDirectory() as tmp:
        original = config.DB_PATH
        config.DB_PATH = os.path.join(tmp, "db", "schema_probe.db")
        try:
            from app.db.database import init_db

            init_db()
            conn = sqlite3.connect(config.DB_PATH)
            conn.row_factory = sqlite3.Row
            tables: dict[str, dict[str, str]] = {}
            for row in conn.execute(
                "SELECT name FROM sqlite_master WHERE type='table' "
                "AND name NOT LIKE 'sqlite_%'"
            ):
                table = row["name"]
                tables[table] = {
                    str(col["name"]): str(col["type"]).upper()
                    for col in conn.execute(f"PRAGMA table_info({table})")
                }
            conn.close()
            return tables
        finally:
            config.DB_PATH = original


def compare() -> dict:
    android = parse_android_entities(ANDROID_ENTITIES)
    desktop = read_desktop_schema()

    missing_tables = sorted(set(android) - set(desktop))
    missing_columns: list[tuple[str, str, str]] = []
    extra_columns: list[tuple[str, str]] = []

    for table, columns in sorted(android.items()):
        have = desktop.get(table, {})
        for column, sql_type in sorted(columns.items()):
            if column not in have:
                missing_columns.append((table, column, sql_type))
    for table, columns in sorted(desktop.items()):
        if table not in android:
            continue
        for column in sorted(columns):
            if column in android[table]:
                continue
            if (table, column) in DESKTOP_ONLY:
                continue
            extra_columns.append((table, column))

    return {
        "android_tables": android,
        "desktop_tables": desktop,
        "missing_tables": missing_tables,
        "missing_columns": missing_columns,
        "extra_columns": extra_columns,
    }


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--strict", action="store_true")
    args = parser.parse_args()

    result = compare()
    android_columns = sum(len(c) for c in result["android_tables"].values())

    print(f"Android @Entity tables   : {len(result['android_tables'])}")
    print(f"Android columns          : {android_columns}")
    print(f"Missing tables (desktop) : {len(result['missing_tables'])}")
    print(f"Missing columns (desktop): {len(result['missing_columns'])}")
    print(f"Unexplained extras       : {len(result['extra_columns'])}")

    for table in result["missing_tables"]:
        print(f"  MISSING TABLE  {table}")
    for table, column, sql_type in result["missing_columns"]:
        print(f"  MISSING COLUMN {table}.{column} ({sql_type})")
    for table, column in result["extra_columns"]:
        print(f"  EXTRA COLUMN   {table}.{column}")

    if DESKTOP_ONLY:
        print("\nDesktop-only columns (declared intentional):")
        for (table, column), reason in sorted(DESKTOP_ONLY.items()):
            print(f"  {table}.{column} - {reason}")

    failed = bool(
        result["missing_tables"]
        or result["missing_columns"]
        or result["extra_columns"]
    )
    print(f"\nRESULT: {'FAIL' if failed else 'PASS'}")
    return 1 if (failed and args.strict) else 0


if __name__ == "__main__":
    raise SystemExit(main())
