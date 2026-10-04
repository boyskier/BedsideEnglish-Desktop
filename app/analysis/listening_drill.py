"""Measurable, adaptive real-life listening micro-drills."""
from __future__ import annotations

import base64
import hashlib
import json
import os
import random
import re
import wave
from collections.abc import Mapping
from datetime import datetime, timezone
from typing import Any

import config


PACE_DIRECTIONS = {
    "careful": "Speak carefully at a calm conversational pace with clear word boundaries.",
    "natural": "Speak at a natural everyday pace with connected speech, not like a narrator.",
    "fast": "Speak quickly and fluidly like a busy person, with natural reductions but no artificial gaps.",
    "very_fast": "[very fast] Use high-speed delivery with fluid transitions and no dead air.",
}


def load_listening_drills(path: str | None = None) -> list[dict[str, Any]]:
    path = path or config.LISTENING_DRILLS_PATH
    with open(path, encoding="utf-8") as f:
        data = json.load(f)
    return list(data.get("drills") or [])


def validate_drill_bank(drills: list[dict[str, Any]]) -> list[str]:
    errors: list[str] = []
    seen: set[str] = set()
    for drill in drills:
        drill_id = str(drill.get("id") or "")
        if not drill_id:
            errors.append("drill missing id")
        elif drill_id in seen:
            errors.append(f"duplicate drill id: {drill_id}")
        seen.add(drill_id)
        for key in ("category", "context", "transcript", "details", "receptive_tags", "source"):
            if not drill.get(key):
                errors.append(f"{drill_id or '?'} missing {key}")
        for detail in drill.get("details") or []:
            if not detail.get("key") or not detail.get("answers"):
                errors.append(f"{drill_id or '?'} has invalid detail")
        source = drill.get("source") or {}
        if not source.get("type") or not source.get("license"):
            errors.append(f"{drill_id or '?'} source needs type and license")
        if source.get("type") == "recorded" and not source.get("audio_path"):
            errors.append(f"{drill_id or '?'} recorded source needs audio_path")
    return errors


def normalize_heard_text(text: str) -> str:
    text = (text or "").lower().replace("’", "'")
    # Preserve the meaning of negative contractions before punctuation is
    # stripped ("isn't B12" must not score as the detail "B12").
    text = text.replace("n't", " not")
    text = re.sub(r"[^a-z0-9]+", " ", text)
    return " ".join(text.split())


_NEGATION_WORDS = {"not", "no", "never", "without", "neither", "wrong", "incorrect"}
_UNCERTAINTY_WORDS = {
    "maybe", "perhaps", "possibly", "probably", "either", "unsure", "uncertain",
    "guess", "guessing",
}
_CONTRAST_BOUNDARIES = {"but", "rather", "instead", "actually", "correction"}
_CLAUSE_BOUNDARY = "<clause>"


def _tokenize_heard_text(text: str) -> list[str]:
    """Normalize words while retaining punctuation as a scope boundary."""
    raw = (text or "").lower().replace("’", "'").replace("n't", " not")
    # Decimal punctuation is part of one value (26.50 / 26,50), not a clause.
    raw = re.sub(r"(?<=\d)[.,](?=\d)", " ", raw)
    chunks = re.split(r"[.;,!?]+|\n+", raw)
    words: list[str] = []
    for chunk in chunks:
        normalized = normalize_heard_text(chunk)
        if not normalized:
            continue
        if words:
            words.append(_CLAUSE_BOUNDARY)
        words.extend(normalized.split())
    return words


def _phrase_occurrences(words: list[str], phrase: str) -> list[tuple[int, int]]:
    target = phrase.split()
    if not target or len(target) > len(words):
        return []
    return [
        (start, start + len(target))
        for start in range(len(words) - len(target) + 1)
        if words[start:start + len(target)] == target
    ]


def _last_boundary(words: list[str], start: int) -> int:
    for index in range(start - 1, -1, -1):
        if words[index] == _CLAUSE_BOUNDARY or words[index] in _CONTRAST_BOUNDARIES:
            return index
    return -1


def _occurrence_rejection_reason(
    words: list[str], start: int, end: int, target: list[str],
    competing_surfaces: set[str] | None = None,
) -> str | None:
    """Reject a token match when the learner explicitly disowns or hedges it.

    This is intentionally conservative. A correct token embedded in "not B12" or
    "maybe B12 or D12" is not evidence that the detail was understood. A later
    contrast correction ("not D12, but B12") starts a fresh scope.
    """
    boundary = _last_boundary(words, start)
    prefix = words[max(boundary + 1, start - 7):start]
    next_boundary = next(
        (
            index for index in range(end, len(words))
            if words[index] == _CLAUSE_BOUNDARY
            or words[index] in _CONTRAST_BOUNDARIES
        ),
        len(words),
    )
    suffix = words[end:min(next_boundary, end + 4)]
    target_starts_negative = bool(target and target[0] in _NEGATION_WORDS)

    negative_positions = [
        index for index, word in enumerate(prefix) if word in _NEGATION_WORDS
    ]
    # "isn't due until Monday" affirms Monday as the deadline; the negation
    # scopes over an earlier due date, not over the value after "until".
    until_releases_negation = bool(
        negative_positions
        and "until" in prefix
        and prefix.index("until") > negative_positions[-1]
    )
    if (
        not target_starts_negative
        and negative_positions
        and not until_releases_negation
    ):
        return "negated"
    if suffix[:2] in (
        ["is", "wrong"], ["was", "wrong"], ["is", "incorrect"],
        ["was", "incorrect"], ["is", "not"], ["was", "not"],
    ):
        return "negated"

    # A comma-delimited correction can explicitly retract the value before it:
    # "B12, no, D12" / "B12, actually no, D12". Punctuation is otherwise a
    # scope boundary, so inspect only the immediately following mini-clause.
    if end < len(words) and words[end] == _CLAUSE_BOUNDARY:
        correction_end = next(
            (
                index for index in range(end + 1, len(words))
                if words[index] == _CLAUSE_BOUNDARY
            ),
            len(words),
        )
        correction = words[end + 1:correction_end]
        replacement_end = next(
            (
                index for index in range(correction_end + 1, len(words))
                if words[index] == _CLAUSE_BOUNDARY
            ),
            len(words),
        )
        replacement = words[correction_end + 1:replacement_end]
        exact_marker = correction in (
            ["no"], ["sorry"], ["actually", "no"], ["sorry", "no"],
        )
        replacement_starts_like_detail = any(
            any(char.isdigit() for char in token)
            for token in replacement[:2]
        )
        replacement_is_competing_relation = any(
            _phrase_occurrences(replacement, surface)
            for surface in (competing_surfaces or set())
            if surface
        )
        if exact_marker and (
            replacement_starts_like_detail or replacement_is_competing_relation
        ):
            return "self_corrected"

    if any(word in _UNCERTAINTY_WORDS for word in prefix):
        return "uncertain"
    if "not" in prefix and "sure" in prefix:
        return "uncertain"
    if any(word in _UNCERTAINTY_WORDS for word in suffix[:2]):
        return "uncertain"
    # Alternatives are candidate stuffing, not a committed answer. Limit the
    # window so an unrelated "or" elsewhere in a long read-back does not taint
    # every detail.
    nearby = words[
        max(boundary + 1, start - 2):min(next_boundary, end + 3)
    ]
    if "or" in nearby or "either" in nearby:
        return "alternative_list"
    return None


def _span_distance(first: tuple[int, int], second: tuple[int, int]) -> int:
    if first[1] <= second[0]:
        return second[0] - first[1]
    if second[1] <= first[0]:
        return first[0] - second[1]
    return 0


_NUMBER_WORDS = {
    "zero", "one", "two", "three", "four", "five", "six", "seven", "eight",
    "nine", "ten", "eleven", "twelve", "thirteen", "fourteen", "fifteen",
    "sixteen", "seventeen", "eighteen", "nineteen", "twenty", "thirty",
    "forty", "fifty", "hundred", "thousand",
}


def _value_shape(tokens: list[str]) -> str:
    tokens = [token for token in tokens if token]
    if not tokens:
        return "empty"
    if any(
        any(char.isalpha() for char in token)
        and any(char.isdigit() for char in token)
        for token in tokens
    ):
        return "code"
    if (
        len(tokens) >= 2
        and len(tokens[0]) == 1
        and tokens[0].isalpha()
        and (tokens[1].isdigit() or tokens[1] in _NUMBER_WORDS)
    ):
        return "code"
    if all(token.isdigit() or token in _NUMBER_WORDS for token in tokens):
        return "number"
    return "word"


def _slash_lists_competing_value(
    drill: dict[str, Any], detail: dict[str, Any], answer: str, candidate: str,
) -> bool:
    """Distinguish alternatives from compact separators between known fields.

    Shape alone is not enough: ``Thursday noon / Monday morning`` contains two
    word-shaped values, but each belongs to a different detail in the drill.
    Conversely, an unknown same-shaped neighbour such as ``B12 / D12`` is an
    uncommitted candidate list and must not receive credit for B12.
    """
    if "/" not in answer:
        return False
    parts = answer.split("/")
    target_tokens = normalize_heard_text(candidate).split()
    target_shape = _value_shape(target_tokens)
    accepted_by_key: dict[str, set[str]] = {
        str(item.get("key") or ""): {
            normalize_heard_text(str(value))
            for value in (item.get("answers") or [])
            if normalize_heard_text(str(value))
        }
        for item in (drill.get("details") or [])
    }

    def belongs_to_known_detail(tokens: list[str]) -> bool:
        return any(
            _phrase_occurrences(tokens, accepted)
            for accepted_values in accepted_by_key.values()
            for accepted in accepted_values
        )

    for index, part in enumerate(parts):
        part_tokens = _tokenize_heard_text(part)
        if not _phrase_occurrences(part_tokens, " ".join(target_tokens)):
            continue
        neighbours: list[list[str]] = []
        if index > 0:
            left = _tokenize_heard_text(parts[index - 1])
            neighbours.append(left[-2:])
        if index + 1 < len(parts):
            right = _tokenize_heard_text(parts[index + 1])
            first_clause = right[:right.index(_CLAUSE_BOUNDARY)] if _CLAUSE_BOUNDARY in right else right
            neighbours.append(first_clause[:2])
        for tokens in neighbours:
            if not tokens or belongs_to_known_detail(tokens):
                continue
            if _value_shape(tokens) == target_shape:
                return True
    return False


def _relation_matches(
    drill: dict[str, Any], detail: dict[str, Any], words: list[str],
    occurrence: tuple[int, int],
) -> bool:
    """Bind a free-text value to the closest subject/destination cue.

    Structured answers are already bound by their field key and skip this
    check. Free-text mapping drills opt in with ``relation_group`` and
    ``relation_cues``. This prevents answers such as "Marcus 26.50, Lena 31"
    from receiving credit merely because both correct numbers are present.
    """
    group = detail.get("relation_group")
    own_cues = detail.get("relation_cues") or []
    if not group or not own_cues:
        return True

    grouped = [
        item for item in (drill.get("details") or [])
        if item.get("relation_group") == group
    ]
    distances: list[tuple[tuple[int, int, int], str]] = []
    for item in grouped:
        for raw_cue in item.get("relation_cues") or []:
            cue = normalize_heard_text(str(raw_cue))
            for cue_span in _phrase_occurrences(words, cue):
                between_start = min(occurrence[1], cue_span[1])
                between_end = max(occurrence[0], cue_span[0])
                bridge = words[between_start:between_end]
                follows_value = 1 if cue_span[0] >= occurrence[1] else 0
                crosses_clause = _CLAUSE_BOUNDARY in bridge
                value_prefix = words[max(0, occurrence[0] - 2):occurrence[0]]
                # Natural announcements may name the destination first and
                # identify its carriage group in the next clause: "if you're
                # for Hove, ... the rear three". Allow that explicit link, but
                # keep ordinary cross-clause proximity from binding relations.
                if crosses_clause and not (follows_value and "for" in value_prefix):
                    continue
                raw_distance = _span_distance(occurrence, cue_span)
                # Support both "front Brighton" and "Brighton for front".
                # An explicit post-value connector is stronger than a nearby
                # cue from the preceding relation (e.g. "... and Hove for rear").
                explicit_post_link = follows_value and any(
                    token in {"for", "belongs", "goes", "means"}
                    for token in bridge
                )
                adjusted_distance = raw_distance
                if explicit_post_link:
                    adjusted_distance -= 1
                elif follows_value:
                    adjusted_distance += 1
                distances.append((
                    (adjusted_distance, raw_distance, follows_value),
                    str(item.get("key")),
                ))
    if not distances:
        return False
    nearest = min(distance for distance, _ in distances)
    max_distance = max(1, int(detail.get("relation_max_distance") or 7))
    nearest_keys = {key for distance, key in distances if distance == nearest}
    return nearest[1] <= max_distance and nearest_keys == {str(detail.get("key"))}


def _score_one_detail(
    drill: dict[str, Any], detail: dict[str, Any], answer: str, *, structured: bool,
) -> tuple[str | None, str | None]:
    words = _tokenize_heard_text(answer)
    rejection: str | None = None
    relation_group = detail.get("relation_group")
    competing_surfaces = {
        normalize_heard_text(str(surface))
        for other in (drill.get("details") or [])
        if relation_group
        and other.get("relation_group") == relation_group
        and other.get("key") != detail.get("key")
        for surface in (other.get("answers") or [])
    }
    # Prefer the longest accepted surface so "gate B twelve" is evaluated as
    # one phrase instead of a shorter overlapping alias.
    variants = sorted(
        (str(value) for value in (detail.get("answers") or [])),
        key=lambda value: len(normalize_heard_text(value).split()),
        reverse=True,
    )
    for variant in variants:
        surfaces = {normalize_heard_text(variant)}
        if structured:
            prefixes = {
                normalize_heard_text(str(detail.get("key") or "")),
                normalize_heard_text(str(detail.get("label") or "")),
                *(normalize_heard_text(str(cue)) for cue in detail.get("relation_cues") or []),
            }
            candidate_words = normalize_heard_text(variant).split()
            for prefix in prefixes:
                prefix_words = prefix.split()
                if prefix_words and candidate_words[:len(prefix_words)] == prefix_words:
                    remainder = " ".join(candidate_words[len(prefix_words):])
                    if remainder:
                        surfaces.add(remainder)
        for candidate in surfaces:
            target = candidate.split()
            for occurrence in _phrase_occurrences(words, candidate):
                if _slash_lists_competing_value(drill, detail, answer, candidate):
                    rejection = rejection or "alternative_list"
                    continue
                reason = _occurrence_rejection_reason(
                    words, *occurrence, target,
                    competing_surfaces=competing_surfaces,
                )
                if reason:
                    rejection = rejection or reason
                    continue
                if not structured and not _relation_matches(drill, detail, words, occurrence):
                    rejection = rejection or "relation_mismatch"
                    continue
                return variant, None
    return None, rejection or "not_found"


def score_detail_recall(
    drill: dict[str, Any], answer: str | Mapping[str, Any],
) -> dict[str, Any]:
    """Score exact details from either a read-back or per-detail fields.

    Mapping answers bind each value to its detail key, which is the preferred
    path for relation-heavy drills. Plain text remains supported for existing
    callers and data, with explicit negation, uncertainty, alternative-list,
    and relation checks.
    """
    structured = isinstance(answer, Mapping)
    results = []
    for detail in drill.get("details") or []:
        key = str(detail.get("key") or "")
        detail_answer = answer.get(key, "") if structured else answer
        score_as_structured = structured
        if structured and not str(detail_answer or "").strip():
            # The UI allows a full read-back plus selected per-detail fields.
            # Blank fields fall back to relation-aware free text; explicitly
            # filled fields remain authoritatively bound to their label.
            fallback = answer.get("__free_text__", "")
            if str(fallback or "").strip():
                detail_answer = fallback
                score_as_structured = False
        if isinstance(detail_answer, (list, tuple)):
            detail_answer = " ".join(str(value) for value in detail_answer)
        matched, reason = _score_one_detail(
            drill, detail, str(detail_answer or ""), structured=score_as_structured,
        )
        results.append({
            "key": detail.get("key"),
            "label": detail.get("label") or detail.get("key"),
            "correct": matched is not None,
            "matched": matched,
            "reason": None if matched is not None else reason,
            "accepted_answers": list(detail.get("answers") or []),
        })
    correct = sum(1 for item in results if item["correct"])
    total = len(results)
    return {
        "details_correct": correct,
        "details_total": total,
        "accuracy": correct / total if total else 0.0,
        "detail_results": results,
    }


REPAIR_PATTERNS = {
    "repeat": ("say that again", "repeat", "what was that", "sorry"),
    "slow": ("slow down", "more slowly", "too fast"),
    "chunk": ("one at a time", "break that down", "chunk"),
    "confirm": ("did you say", "was that", "let me confirm", "so that's"),
}


def detect_repair_strategies(text: str) -> list[str]:
    normalized = normalize_heard_text(text)
    return [
        name for name, patterns in REPAIR_PATTERNS.items()
        if any(normalize_heard_text(p) in normalized for p in patterns)
    ]


def _parse_due(value: Any) -> datetime | None:
    if not value:
        return None
    try:
        dt = datetime.fromisoformat(str(value))
        return dt.replace(tzinfo=timezone.utc) if dt.tzinfo is None else dt
    except (TypeError, ValueError):
        return None


def _unaided_evidence(attempt: dict[str, Any]) -> tuple[int, int, float] | None:
    """Return mastery-bearing evidence, with a safe legacy fallback.

    New rows always contain the explicit ``unaided_accuracy`` key. A NULL value
    means the submitted answer followed help and must not affect mastery. Older
    dictionaries/DB exports lack the key, so their detail score is accepted only
    when no replay, reveal, or repair was recorded.
    """
    if "unaided_accuracy" in attempt:
        value = attempt.get("unaided_accuracy")
        if value is None:
            return None
        total = int(attempt.get("unaided_details_total") or attempt.get("details_total") or 0)
        correct = int(attempt.get("unaided_details_correct") or 0)
        return correct, total, float(value)

    assisted = any(int(attempt.get(key) or 0) > 0 for key in (
        "replay_count", "clean_replay_count", "reveal_count", "repair_count",
    ))
    if assisted:
        return None
    total = int(attempt.get("details_total") or 0)
    correct = max(0, min(total, int(attempt.get("details_correct") or 0)))
    return correct, total, (correct / total if total else 0.0)


def _assisted_evidence(attempt: dict[str, Any]) -> tuple[int, int, float] | None:
    if "assisted_accuracy" in attempt:
        value = attempt.get("assisted_accuracy")
        if value is None:
            return None
        total = int(attempt.get("assisted_details_total") or attempt.get("details_total") or 0)
        correct = int(attempt.get("assisted_details_correct") or 0)
        return correct, total, float(value)
    if _unaided_evidence(attempt) is not None:
        return None
    total = int(attempt.get("details_total") or 0)
    correct = max(0, min(total, int(attempt.get("details_correct") or 0)))
    return correct, total, (correct / total if total else 0.0)


def choose_adaptive_drill(
    drills: list[dict[str, Any]],
    attempts: list[dict[str, Any]] | None = None,
    max_difficulty: int | None = None,
    rng=random,
) -> dict[str, Any]:
    """Prefer due items and weak receptive tags while preserving surprise."""
    if not drills:
        return {}
    attempts = attempts or []
    now = datetime.now(timezone.utc)
    by_id: dict[str, list[dict[str, Any]]] = {}
    tag_scores: dict[str, list[float]] = {}
    evidence_attempts = 0
    for attempt in attempts:
        by_id.setdefault(str(attempt.get("drill_id") or ""), []).append(attempt)
        evidence = _unaided_evidence(attempt)
        if evidence is None:
            continue
        _, _, accuracy = evidence
        evidence_attempts += 1
        tags = attempt.get("skill_tags") or []
        if isinstance(tags, str):
            try:
                tags = json.loads(tags)
            except ValueError:
                tags = []
        for tag in tags:
            tag_scores.setdefault(str(tag), []).append(accuracy)

    overall = [score for values in tag_scores.values() for score in values]
    mean_accuracy = sum(overall) / len(overall) if overall else 0.0
    inferred_cap = 1
    if evidence_attempts >= 3 and mean_accuracy >= 0.65:
        inferred_cap = 2
    if evidence_attempts >= 8 and mean_accuracy >= 0.78:
        inferred_cap = 3
    if evidence_attempts >= 15 and mean_accuracy >= 0.88:
        inferred_cap = 4
    difficulty_cap = max_difficulty or inferred_cap
    eligible = [d for d in drills if int(d.get("difficulty") or 1) <= difficulty_cap] or drills

    ranked: list[tuple[float, dict[str, Any]]] = []
    for drill in eligible:
        previous = by_id.get(str(drill.get("id") or ""), [])
        due = False
        if previous:
            oldest = datetime.min.replace(tzinfo=timezone.utc)
            latest = max(
                previous,
                key=lambda attempt: _parse_due(attempt.get("created_at")) or oldest,
            )
            due = (_parse_due(latest.get("next_due_at")) or now) <= now
        practice_penalty = len(previous) * 2.5
        weak_bonus = 0.0
        for tag in drill.get("receptive_tags") or []:
            scores = tag_scores.get(str(tag), [])
            mastery = sum(scores) / len(scores) if scores else 0.35
            weak_bonus += (1.0 - mastery) * 2.0
        due_bonus = 8.0 if due and previous else 0.0
        novelty_bonus = 5.0 if not previous else 0.0
        jitter = rng.random() * 0.5
        ranked.append((due_bonus + novelty_bonus + weak_bonus - practice_penalty + jitter, drill))
    best = max(score for score, _ in ranked)
    pool = [drill for score, drill in ranked if score >= best - 0.25]
    return dict(rng.choice(pool))


def progress_summary(attempts: list[dict[str, Any]]) -> dict[str, Any]:
    unaided = [evidence for attempt in attempts if (evidence := _unaided_evidence(attempt))]
    assisted = [evidence for attempt in attempts if (evidence := _assisted_evidence(attempt))]
    total_details = sum(total for _, total, _ in unaided)
    correct_details = sum(correct for correct, _, _ in unaided)
    assisted_total = sum(total for _, total, _ in assisted)
    assisted_correct = sum(correct for correct, _, _ in assisted)
    first_pass = sum(
        int(bool(attempt.get("first_pass_correct")))
        for attempt in attempts if _unaided_evidence(attempt) is not None
    )
    repairs = sum(int(a.get("repair_count") or 0) for a in attempts)
    tag_values: dict[str, list[float]] = {}
    for attempt in attempts:
        evidence = _unaided_evidence(attempt)
        if evidence is None:
            continue
        _, _, accuracy = evidence
        tags = attempt.get("skill_tags") or []
        if isinstance(tags, str):
            try:
                tags = json.loads(tags)
            except ValueError:
                tags = []
        for tag in tags:
            tag_values.setdefault(str(tag), []).append(accuracy)
    mastery = {
        tag: sum(values) / len(values)
        for tag, values in tag_values.items() if values
    }
    weakest = min(mastery, key=mastery.get) if mastery else None
    return {
        "attempts": len(attempts),
        "unaided_attempts": len(unaided),
        "assisted_attempts": len(assisted),
        "details_correct": correct_details,
        "details_total": total_details,
        "detail_accuracy": correct_details / total_details if total_details else 0.0,
        "unaided_accuracy": correct_details / total_details if total_details else 0.0,
        "assisted_details_correct": assisted_correct,
        "assisted_details_total": assisted_total,
        "assisted_accuracy": assisted_correct / assisted_total if assisted_total else 0.0,
        "first_pass_successes": first_pass,
        "repair_count": repairs,
        "weakest_tag": weakest,
        "tag_mastery": mastery,
    }


def _cache_key(drill: dict[str, Any], accent: str, pace: str, voice: str, model: str) -> str:
    payload = json.dumps({
        "id": drill.get("id"), "text": drill.get("transcript"), "accent": accent,
        "pace": pace, "voice": voice, "model": model,
    }, sort_keys=True, ensure_ascii=False)
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()[:24]


def _read_wav(path: str) -> tuple[bytes, int]:
    with wave.open(path, "rb") as wf:
        return wf.readframes(wf.getnframes()), wf.getframerate()


def _write_wav(path: str, pcm: bytes, rate: int) -> None:
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with wave.open(path, "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(rate)
        wf.writeframes(pcm)


#: Ceiling for the generated-narration cache (ledger INF-12). Android bounds its
#: in-memory equivalent by entry count; a disk cache that survives restarts is
#: better bounded by size, since the whole reason it exists is to stop re-paying
#: for TTS. At roughly 200 KB per clip this holds several hundred of them, which
#: is far more than a learner revisits, while staying an unremarkable amount of
#: disk to find in an app folder.
LISTENING_CACHE_MAX_BYTES = 128 * 1024 * 1024


def _touch(path: str) -> None:
    """Mark a cache hit, so eviction is least-recently-*used* and not oldest.

    Without this a clip the learner replays every day is evicted on its
    birthday, and the next replay pays for the same audio again — the exact
    cost the cache exists to avoid.
    """
    try:
        os.utime(path, None)
    except OSError:
        pass


def prune_listening_cache(
    cache_dir: str, keep: str = "", max_bytes: int = LISTENING_CACHE_MAX_BYTES,
) -> list[str]:
    """Evict least-recently-used clips until the cache fits, and say what went.

    `keep` is never evicted: it is the clip the caller just wrote and is about
    to play, and a cache that deletes the file it was asked for is worse than
    no cache at all.
    """
    try:
        entries = []
        for name in os.listdir(cache_dir):
            if not name.endswith(".wav"):
                continue
            full = os.path.join(cache_dir, name)
            try:
                stat = os.stat(full)
            except OSError:
                continue
            entries.append((stat.st_mtime, stat.st_size, full))
    except OSError:
        return []

    total = sum(size for _mtime, size, _full in entries)
    if total <= max_bytes:
        return []

    keep_real = os.path.realpath(keep) if keep else ""
    removed: list[str] = []
    for _mtime, size, full in sorted(entries):
        if total <= max_bytes:
            break
        if keep_real and os.path.realpath(full) == keep_real:
            continue
        try:
            os.remove(full)
        except OSError:
            continue
        total -= size
        removed.append(full)
    return removed


def _extract_generate_content_audio(response) -> bytes:
    for candidate in getattr(response, "candidates", None) or []:
        content = getattr(candidate, "content", None)
        for part in getattr(content, "parts", None) or []:
            inline = getattr(part, "inline_data", None)
            if inline and getattr(inline, "data", None):
                return inline.data
    raise ValueError("Gemini TTS returned no audio part")


def synthesize_listening_audio(
    drill: dict[str, Any],
    accent: str,
    pace: str,
    voice: str = "Kore",
    cache_dir: str | None = None,
) -> tuple[bytes, int, dict[str, Any]]:
    """Generate or load exact-script Gemini TTS audio for one drill."""
    source = drill.get("source") or {}
    if source.get("type") == "recorded":
        path = source.get("audio_path") or ""
        if not os.path.isabs(path):
            path = os.path.join(config.DATA_DIR, path)
        pcm, rate = _read_wav(path)
        return pcm, rate, {"source": "recorded", "path": path, "license": source.get("license")}

    api_key = os.environ.get("GEMINI_API_KEY", "")
    if not api_key:
        raise ValueError("GEMINI_API_KEY is required for generated listening audio")
    model = os.environ.get("GEMINI_TTS_MODEL", "gemini-3.1-flash-tts-preview")
    cache_dir = cache_dir or config.LISTENING_AUDIO_CACHE_DIR
    cache_path = os.path.join(cache_dir, _cache_key(drill, accent, pace, voice, model) + ".wav")
    if os.path.exists(cache_path):
        pcm, rate = _read_wav(cache_path)
        _touch(cache_path)
        return pcm, rate, {"source": "gemini_tts_cache", "path": cache_path, "model": model}

    from app.analysis.prompt_builder import LISTENING_ACCENTS
    accent_name = LISTENING_ACCENTS.get(accent, LISTENING_ACCENTS["us"])[0]
    pace_direction = PACE_DIRECTIONS.get(pace, PACE_DIRECTIONS["natural"])
    prompt = (
        "# AUDIO PROFILE\n"
        f"A fluent everyday English speaker using a natural {accent_name} accent. "
        "Never caricature the accent.\n"
        "# SCENE\n"
        f"{drill.get('context', 'An ordinary real-life exchange.')}\n"
        "# DIRECTOR'S NOTES\n"
        f"Pace: {pace_direction}\n"
        "Articulation: Use realistic connected speech. Do not add, remove, or paraphrase words.\n"
        f"Accent: Natural {accent_name}.\n"
        "# TRANSCRIPT\n"
        f"{drill.get('transcript', '')}"
    )

    from google import genai
    from google.genai import types
    client = genai.Client(api_key=api_key)
    pcm: bytes
    try:
        interaction = client.interactions.create(
            model=model,
            input=prompt,
            response_format={"type": "audio"},
            generation_config={"speech_config": [{"voice": voice}]},
        )
        data = interaction.output_audio.data
        pcm = base64.b64decode(data) if isinstance(data, str) else bytes(data)
    except Exception:
        response = client.models.generate_content(
            model=model,
            contents=prompt,
            config=types.GenerateContentConfig(
                response_modalities=["AUDIO"],
                speech_config=types.SpeechConfig(
                    voice_config=types.VoiceConfig(
                        prebuilt_voice_config=types.PrebuiltVoiceConfig(voice_name=voice)
                    )
                ),
            ),
        )
        pcm = _extract_generate_content_audio(response)

    rate = 24000
    # Some SDK/model combinations return a WAV container rather than raw PCM.
    if pcm[:4] == b"RIFF":
        import io
        with wave.open(io.BytesIO(pcm), "rb") as wf:
            rate = wf.getframerate()
            pcm = wf.readframes(wf.getnframes())
    _write_wav(cache_path, pcm, rate)
    prune_listening_cache(cache_dir, keep=cache_path)
    return pcm, rate, {"source": "gemini_tts", "path": cache_path, "model": model}
