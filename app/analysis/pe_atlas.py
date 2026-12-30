"""Authored P/E cards and Android animation/camera rules, without UI dependencies."""
from __future__ import annotations

import json
from functools import lru_cache
from app.analysis.kmle_cpx import data_path


@lru_cache(maxsize=1)
def load_cards() -> tuple[dict, ...]:
    with open(data_path('pe_atlas/pe_atlas.json'), encoding='utf-8') as f:
        root = json.load(f)
    return tuple(root['cards'])


def pick(value, lang: str, fallback=''):
    if not isinstance(value, dict):
        return fallback
    return value.get(lang) or value.get('en') or next(iter(value.values()), fallback)


def for_maneuvers(cards, maneuvers):
    seen = set()
    result = []
    for maneuver in maneuvers:
        for card in cards:
            if card.get('maneuver') == maneuver and card['id'] not in seen:
                seen.add(card['id'])
                result.append(card)
    return result


def exam_maneuvers(case):
    from app.analysis.sp_script import parse
    script = parse(case)
    return list(dict.fromkeys(f.maneuver for f in script.exam)) if script else []


def position(figure, elapsed_ms: float) -> float:
    frames = figure.get('frames', [])
    if not frames:
        return 0.0
    diagram = bool(figure.get('region'))
    if not diagram and len(frames)<2:
        return 0.0
    transition = max(1, figure.get('transition_ms', 700 if diagram else 800))
    holds = [max(0, f.get('hold_ms', 1600 if diagram else 1400)) for f in frames]
    remaining = elapsed_ms % sum(h + transition for h in holds)
    for i, hold in enumerate(holds):
        if remaining < hold:
            return float(i)
        remaining -= hold
        if remaining < transition:
            # cut keeps the old pose until the next authored panel.
            return float(i) if frames[i].get('cut_to_next', False) else i + remaining / transition
        remaining -= transition
    return 0.0


def camera_drag(elevation, azimuth, dx, dy, width, height):
    return (max(0, min(90, elevation + dy / max(1, height) * 120)),
            (azimuth - dx / max(1, width) * 300) % 360)
