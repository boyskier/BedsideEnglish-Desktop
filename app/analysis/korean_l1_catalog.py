"""Compatibility facade for the former Korean-only L1 catalog.

New code should import :mod:`app.analysis.l1_interference_catalog` directly.
The old API remains for stored golden vectors and third-party callers.
"""
from __future__ import annotations

from dataclasses import dataclass

from app.analysis import l1_interference_catalog as _catalog


@dataclass(frozen=True)
class L1Pattern:
    category: str
    title_en: str
    title_ko: str
    hint: str
    examples: tuple[tuple[str, str], ...]


_KOREAN_TITLES = {
    "ko.articles": "관사 누락/오용",
    "ko.plurals": "복수형 및 가산성",
    "ko.tense": "시제·상 및 조동사",
    "ko.prepositions": "조사와 전치사",
    "ko.word_order": "어순과 의문문 도치",
    "ko.collocation": "한국어 연어의 직역",
    "ko.konglish": "콩글리시",
    "ko.register": "높임법과 영어식 완곡 표현",
}

PATTERNS = [
    L1Pattern(
        category=item.category,
        title_en=item.title,
        title_ko=_KOREAN_TITLES.get(item.id, ""),
        hint=item.transfer_hint,
        examples=((item.original, item.corrected),),
    )
    for item in _catalog.PROFILES["ko"].patterns
]


def is_korean(native_language: str | None) -> bool:
    return _catalog.normalize_language_code(native_language) == "ko"


def prompt_note(native_language: str | None) -> str:
    if not is_korean(native_language):
        return ""
    lines = [
        f'- {item.category}: {item.hint} (e.g. "{item.examples[0][0]}" -> "{item.examples[0][1]}")'
        for item in PATTERNS
    ]
    return "KOREAN L1 INTERFERENCE WATCHLIST\n" + "\n".join(lines)


def classify(original: str, corrected: str, explanation: str, category: str) -> str | None:
    return _catalog.classify("ko", original, corrected, explanation, category)


__all__ = ["L1Pattern", "PATTERNS", "is_korean", "prompt_note", "classify"]
