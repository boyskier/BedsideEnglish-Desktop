import ast
import json
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]


def _translation_keys(path):
    with path.open(encoding="utf-8") as handle:
        return set(json.load(handle))


def _feature_keys(path):
    # survival_tab.py intentionally retains its historical UTF-8 BOM.
    tree = ast.parse(path.read_text(encoding="utf-8-sig"))
    keys = set()
    for node in ast.walk(tree):
        if not isinstance(node, ast.Call) or not node.args:
            continue
        if not isinstance(node.func, ast.Name) or node.func.id != "t":
            continue
        first = node.args[0]
        if isinstance(first, ast.Constant) and isinstance(first.value, str):
            if first.value.startswith(("listening_lab.", "survival.")):
                keys.add(first.value)
    return keys


def test_survival_and_listening_lab_keys_exist_in_english_template_and_korean():
    used = set()
    for relative in ("app/ui/listening_lab_window.py", "app/ui/survival_tab.py"):
        used.update(_feature_keys(ROOT / relative))
    template = _translation_keys(ROOT / "app/i18n/locales/_template.json")
    korean = _translation_keys(ROOT / "app/i18n/locales/ko.json")
    assert used <= template
    assert used <= korean
    assert len(used) >= 70
