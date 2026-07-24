"""Mistake Genome: learner-friendly rollup of recurring English errors."""
from __future__ import annotations

from collections import Counter
from typing import Any

from app.analysis.l1_stats import CATEGORY_LABELS


def build_mistake_genome(error_items: list[dict], max_categories: int = 5) -> dict[str, Any]:
    active = [item for item in error_items if item.get("state") != "mastered"]
    mastered = [item for item in error_items if item.get("state") == "mastered"]

    counts: Counter[str] = Counter()
    weighted: Counter[str] = Counter()
    stubborn: list[dict] = []
    for item in error_items:
        key = str(item.get("category") or "other")
        if key not in CATEGORY_LABELS:
            key = "other"
        seen = int(item.get("seen_count") or 0)
        lapses = int(item.get("lapses") or 0)
        counts[key] += 1
        weighted[key] += max(1, seen) + lapses * 2
        if item.get("state") != "mastered" and (lapses >= 2 or seen >= 3):
            stubborn.append(item)

    total_weight = sum(weighted.values())
    top = []
    for key, value in weighted.most_common(max_categories):
        pct = round(value / total_weight * 100, 1) if total_weight else 0.0
        top.append({
            "category": key,
            "label": CATEGORY_LABELS.get(key, key),
            "weight": value,
            "percentage": pct,
            "count": counts[key],
        })

    if not error_items:
        headline = "No mistake pattern yet"
        advice = "Complete two or three sessions so the app can detect recurring patterns."
    elif top:
        headline = f"Dominant pattern: {top[0]['label']}"
        advice = _advice_for(top[0]["category"])
    else:
        headline = "Mistakes are mostly under control"
        advice = "Keep rotating short speaking missions so mastered errors stay automatic."

    return {
        "total_items": len(error_items),
        "active_items": len(active),
        "mastered_items": len(mastered),
        "top_categories": top,
        "stubborn_items": sorted(
            stubborn,
            key=lambda item: ((item.get("lapses") or 0), (item.get("seen_count") or 0)),
            reverse=True,
        )[:5],
        "headline": headline,
        "advice": advice,
    }


def _advice_for(category: str) -> str:
    advice = {
        "articles": "Drill noun frames out loud: a symptom, the pain, my medication.",
        "plurals": "Read medication lists and symptom lists aloud, exaggerating final -s.",
        "verb_tense": "Practice timelines: started, has been going on, is getting worse.",
        "prepositions": "Drill common clinical chunks: on metformin, allergic to, pain in.",
        "word_order": "Use simple clinical sentence frames before adding detail.",
        "word_choice": "Build a personal phrase bank from corrected sentences.",
        "konglish": "Replace direct translations with standard US clinical phrases.",
        "register": "Practice saying the same idea for a patient, nurse, and attending.",
        "pronunciation": "Prioritize stress, numbers, and medication names over accent.",
        "other": "Review your saved corrections and group them into phrase families.",
    }
    return advice.get(category, advice["other"])
