"""LOG-24 — catalog search over the encounter case library.

Port of Android `analysis/EncounterCaseSearch.kt`.

With 1,220 cases (CON-01), a flat per-specialty list is not navigable; this is
the scoring half of the browser UI-28 will build on top.

Deliberately literal substring search rather than regex:

  * medical fragments have to match through suffix changes - "trichomonas"
    should find "trichomoniasis" - which a word-boundary regex would miss;
  * punctuation in a query cannot blow up a pattern compile;
  * a multi-word query requires *every* word, so "chest pain" does not return
    every case that mentions a chest.

Only the short query is normalized while the user types; the catalog is
normalized once by :class:`EncounterCaseSearchIndex`.
"""
from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass

_COMBINING = re.compile(r"[̀-ͯ᪰-᫿⃐-⃿︠-︯]+")
_NON_ALNUM = re.compile(r"[^\w\d]+", re.UNICODE)
_UNDERSCORE = re.compile(r"_+")
_WHITESPACE = re.compile(r"\s+")

#: A token this long may match on its first 8 characters, which is what lets
#: "trichomonas" find "trichomoniasis" without a fuzzy index.
_STEM_MIN_LENGTH = 9
_STEM_PREFIX = 8


@dataclass(frozen=True)
class EncounterSearchDocument:
    """Catalog-only projection. The full case JSON stays lazy after selection."""

    title: str = ""
    description: str = ""
    diagnosis: str = ""
    keywords: str = ""
    specialty: str = ""


def normalize_encounter_search_text(value: str) -> str:
    """NFD-strip accents, lowercase, and collapse everything else to single spaces.

    Mirrors Kotlin's `Normalizer.Form.NFD` + `\\p{Mn}` strip + `[^\\p{L}\\p{N}]+`
    replacement. Python's `\\w` also admits `_`, which `\\p{L}\\p{N}` does not, so
    underscores are collapsed explicitly.
    """
    decomposed = unicodedata.normalize("NFD", value or "")
    stripped = _COMBINING.sub("", decomposed)
    lowered = stripped.lower()
    spaced = _UNDERSCORE.sub(" ", _NON_ALNUM.sub(" ", lowered))
    return _WHITESPACE.sub(" ", spaced).strip()


def _prepare(document: EncounterSearchDocument) -> EncounterSearchDocument:
    return EncounterSearchDocument(
        title=normalize_encounter_search_text(document.title),
        description=normalize_encounter_search_text(document.description),
        diagnosis=normalize_encounter_search_text(document.diagnosis),
        keywords=normalize_encounter_search_text(document.keywords),
        specialty=normalize_encounter_search_text(document.specialty),
    )


def _medical_token_matches(text: str, token: str) -> bool:
    """Covers common disease stem changes without a heavy fuzzy index."""
    return token in text or (
        len(token) >= _STEM_MIN_LENGTH and token[:_STEM_PREFIX] in text
    )


def _score_prepared(document: EncounterSearchDocument, normalized_query: str) -> int | None:
    all_text = " ".join((
        document.title, document.description, document.diagnosis,
        document.keywords, document.specialty,
    ))
    tokens = list(dict.fromkeys(t for t in normalized_query.split(" ") if t.strip()))
    if any(not _medical_token_matches(all_text, token) for token in tokens):
        return None

    # A single tier fires: the strongest field/position wins outright, then every
    # token adds its own per-field weight on top.
    if document.diagnosis == normalized_query:
        score = 1000
    elif document.diagnosis.startswith(normalized_query):
        score = 800
    elif normalized_query in document.diagnosis:
        score = 650
    elif document.title == normalized_query:
        score = 600
    elif document.title.startswith(normalized_query):
        score = 500
    elif normalized_query in document.title:
        score = 400
    elif normalized_query in document.description:
        score = 180
    elif normalized_query in document.keywords:
        score = 120
    else:
        score = 0

    for token in tokens:
        if _medical_token_matches(document.diagnosis, token):
            score += 160
        if _medical_token_matches(document.title, token):
            score += 100
        if _medical_token_matches(document.description, token):
            score += 40
        if _medical_token_matches(document.keywords, token):
            score += 25
        if _medical_token_matches(document.specialty, token):
            score += 20
    return score


def encounter_search_score(document: EncounterSearchDocument, query: str) -> int | None:
    """Relevance score, or None when any query token is absent everywhere."""
    normalized_query = normalize_encounter_search_text(query)
    if not normalized_query.strip():
        return 0
    return _score_prepared(_prepare(document), normalized_query)


class EncounterCaseSearchIndex:
    """Pre-normalizes the catalog once so typing only normalizes the query."""

    def __init__(self, documents: dict[str, EncounterSearchDocument]):
        self._documents = {
            case_id: _prepare(document)
            for case_id, document in (documents or {}).items()
        }

    def scores(self, query: str) -> dict[str, int]:
        normalized_query = normalize_encounter_search_text(query)
        if not normalized_query.strip():
            return {}
        result: dict[str, int] = {}
        for case_id, document in self._documents.items():
            score = _score_prepared(document, normalized_query)
            if score is not None:
                result[case_id] = score
        return result
