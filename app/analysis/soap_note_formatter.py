"""Normalize the section labels a provider may put in a plain-text SOAP note.

Port of Android's `ui/SoapNoteFormatter.kt` — ledger LOG-27.

The evaluator occasionally returns a complete SOAP note as one string, using
either the long labels ("SUBJECTIVE:") or their S/O/A/P abbreviations. This is
deliberately a *display* concern: the stored response is left untouched, and an
unlabelled note is shown as-is rather than being forced into a subjective
section.

The Subjective section is the exception: it arrives as the six history-taking
subsections the app grades a history against, and :func:`format_soap_subjective`
turns that object into the labelled block every renderer and exporter shows.
"""
from __future__ import annotations

import json
import re
from typing import Any, Mapping, NamedTuple

_SECTION_ORDER = ("S", "O", "A", "P")

_SECTION_ALIASES = {
    "S": "S", "SUBJECTIVE": "S",
    "O": "O", "OBJECTIVE": "O",
    "A": "A", "ASSESSMENT": "A",
    "P": "P", "PLAN": "P",
}

# Labels are accepted only at the start of a line so prose such as
# "the plan: rest and fluids" is not split into a section.
_SECTION_HEADER = re.compile(
    r"^(?:\s*[-*]\s*)?(S|O|A|P|SUBJECTIVE|OBJECTIVE|ASSESSMENT|PLAN)\s*:\s*",
    re.IGNORECASE | re.MULTILINE,
)


#: The exact marker the evaluator must emit for a history area the learner never
#: asked about.
#:
#: Deliberately one shared constant:
#: :mod:`app.analysis.eval_prompt_builder` instructs the model to write this
#: literal string, :func:`format_soap_subjective` fills it in for a missing
#: subsection, and the renderers colour it. If the three ever drift, an unasked
#: question would silently read like an answered one.
SOAP_NOT_ELICITED = "Not elicited"


class SoapSubjectiveSubsection(NamedTuple):
    """A history-taking area inside the SOAP note's Subjective section.

    ``keys`` lists the JSON names accepted from the model (its own preferred key
    first) so a provider that answers "chief_complaint" instead of "cc" is not
    silently dropped.
    """

    label: str
    keys: tuple[str, ...]


#: The six subsections are the teaching skeleton the app grades a history
#: against. Order is the order they are taught and rendered in.
SOAP_SUBJECTIVE_SUBSECTIONS = (
    SoapSubjectiveSubsection("CC", ("cc", "chief_complaint")),
    SoapSubjectiveSubsection(
        "PI/HPI",
        ("hpi", "pi", "pi_hpi", "present_illness", "history_of_present_illness"),
    ),
    SoapSubjectiveSubsection("PMHx", ("pmhx", "pmh", "past_medical_history")),
    SoapSubjectiveSubsection("FHx", ("fhx", "fh", "family_history")),
    SoapSubjectiveSubsection("SHx", ("shx", "sh", "social_history")),
    SoapSubjectiveSubsection("ROS", ("ros", "review_of_systems")),
)

# Every "Not elicited" marker in the note, so a renderer can style it without
# re-parsing.
_NOT_ELICITED_MARKER = re.compile(r"\bnot\s+elicited\b", re.IGNORECASE)

_SUBJECTIVE_KEY_JUNK = re.compile(r"[^a-z0-9]+")


def not_elicited_ranges(text: str) -> list[tuple[int, int]]:
    """Half-open ``(start, end)`` spans of every "Not elicited" marker in ``text``."""
    return [match.span() for match in _NOT_ELICITED_MARKER.finditer(text or "")]


def _normalize_subjective_key(raw: str) -> str:
    return _SUBJECTIVE_KEY_JUNK.sub("_", str(raw).strip().lower()).strip("_")


def format_soap_subjective(value: Any) -> str:
    """Render the Subjective section of an AI SOAP note.

    A model that returns the structured six-subsection object is flattened to one
    labelled line per subsection, in teaching order, with :data:`SOAP_NOT_ELICITED`
    filled in for anything the model left blank or omitted — an absent key means
    the learner never covered that area, which is exactly the thing the note must
    state out loud rather than leave silent. Any other shape (a plain string from
    an older response, a stored legacy note) is returned untouched, so existing
    sessions and providers that ignore the schema keep rendering as before.
    """
    if value is None:
        return ""
    if not isinstance(value, Mapping):
        return str(value).strip()

    by_key: dict[str, str] = {}
    for raw_key, raw_value in value.items():
        text = "" if raw_value is None else str(raw_value).strip()
        by_key[_normalize_subjective_key(raw_key)] = text

    consumed: set[str] = set()
    lines = []
    for section in SOAP_SUBJECTIVE_SUBSECTIONS:
        consumed.update(section.keys)
        text = next(
            (by_key[key] for key in section.keys if by_key.get(key)),
            SOAP_NOT_ELICITED,
        )
        lines.append(f"{section.label}: {text}")

    # An unexpected extra key is content the learner may still need; show it
    # rather than lose it.
    lines.extend(
        f"{key.upper()}: {text}"
        for key, text in by_key.items()
        if key not in consumed and text
    )
    return "\n".join(lines)


def flatten_soap_note(value: Any) -> str:
    """Flatten the evaluator's ``soap_note`` object into one labelled string.

    This is the shape the tutor prompt and the presentation snapshot store —
    places that hold the note as text rather than as a dict. S/O/A/P order is
    imposed; unknown sections are appended rather than dropped. Only "subjective"
    is structured: it renders as a block of subsection lines under its own label,
    which keeps :func:`format_soap_for_display` parsing it as one S section.
    """
    if value is None:
        return ""
    if not isinstance(value, Mapping):
        return str(value).strip()

    preferred = ("subjective", "objective", "assessment", "plan")
    keys = [key for key in preferred if key in value]
    keys += [key for key in value if key not in preferred and key not in keys]

    parts = []
    for key in keys:
        raw = value.get(key)
        if raw is None:
            continue
        body = (
            format_soap_subjective(raw)
            if key == "subjective"
            else str(raw).strip()
        )
        if not body:
            continue
        label = str(key).upper()
        # The subsection block starts on its own line so the first subsection is
        # not swallowed by the section label. Every other section keeps the
        # original one-line-per-section form, so notes stored before this change
        # and notes stored after it look the same.
        if key == "subjective" and "\n" in body:
            parts.append(f"{label}:\n{body}")
        else:
            parts.append(f"{label}: {body}")
    return "\n".join(parts)


# Desktop-only. Android stores the AI note already flattened to text, so its
# readers never see the object; this app stores `soap_note` as the provider's
# JSON, and History rebuilds an analysis dict straight from that column. A
# caller that wants text therefore has to cope with either shape.
def soap_note_to_text(raw: Any) -> str:
    """:func:`flatten_soap_note` for a note that may still be a JSON string."""
    if isinstance(raw, str):
        stripped = raw.strip()
        if stripped.startswith("{"):
            try:
                parsed = json.loads(stripped)
            except ValueError:
                return stripped
            if isinstance(parsed, dict):
                return flatten_soap_note(parsed)
        return stripped
    return flatten_soap_note(raw)


def format_soap_for_display(note: str) -> str:
    """Return the note with its sections relabelled and ordered S, O, A, P."""
    normalized = (note or "").replace("\r\n", "\n").strip()
    if not normalized:
        return ""

    headers = list(_SECTION_HEADER.finditer(normalized))
    if not headers:
        return normalized

    sections: dict[str, str] = {}
    for index, match in enumerate(headers):
        section = _SECTION_ALIASES.get(match.group(1).upper())
        if section is None:
            continue
        end = headers[index + 1].start() if index + 1 < len(headers) else len(normalized)
        content = normalized[match.end():end].strip()
        # A label with nothing under it contributes no section.
        if content:
            sections[section] = content

    # A stray label alone should not hide the rest of a model response.
    if not sections:
        return normalized

    return "\n\n".join(
        f"{section}:\n{sections[section]}"
        for section in _SECTION_ORDER
        if section in sections
    )


# Desktop-only. Android renders the formatted string straight into a text block;
# this app's SOAP tab renders four separate labelled boxes, so a note that
# arrived as one string has to be split before it can be shown at all.
_PANEL_KEYS = {"S": "subjective", "O": "objective", "A": "assessment", "P": "plan"}


def soap_sections(note: str) -> dict[str, str]:
    """Split a single-string SOAP note into the four keys the SOAP tab renders.

    Returns ``{}`` for a note with no recognisable labels — an unlabelled note is
    prose, and guessing which section it belongs to is what
    :func:`format_soap_for_display` exists to avoid.
    """
    formatted = format_soap_for_display(note)
    if not formatted:
        return {}

    sections: dict[str, str] = {}
    for block in formatted.split("\n\n"):
        label, _, body = block.partition(":\n")
        key = _PANEL_KEYS.get(label)
        if key is not None and body:
            sections[key] = body
    return sections


# UI-11 (Presentation SOAP reference sheet). Android's PresentationSoapSheet.kt
# always tries both shapes regardless of source, since the AI note and the
# student's own note arrive in different formats: the AI note is free text
# with S:/O:/A:/P: markers (path 2 below), while the student's note is
# submitted as a JSON object of the four fields (path 1) — see
# ``session_base._check_soap_note_dialog``. Content is never dropped: a note
# with neither shape is shown as a single unlabelled section rather than
# hidden or truncated.
_PANEL_LABELS = {
    "subjective": "S  Subjective",
    "objective": "O  Objective",
    "assessment": "A  Assessment",
    "plan": "P  Plan",
}
_PANEL_ORDER = ("subjective", "objective", "assessment", "plan")


def presentation_soap_sections(raw_note) -> list[tuple[str | None, str]]:
    """Parse a presentation SOAP note into ``(label_or_None, body)`` pairs.

    Tries, in order: (1) a JSON object with subjective/objective/assessment/plan
    keys, (2) S:/O:/A:/P: text markers (:func:`soap_sections`), (3) the raw text
    as one unlabelled section. Returns ``[]`` only for empty/missing input.
    """
    note = raw_note
    if isinstance(note, str):
        text = note.strip()
        if not text:
            return []
        try:
            parsed = json.loads(text)
        except (ValueError, TypeError):
            parsed = None
        if isinstance(parsed, dict):
            note = parsed

    if isinstance(note, dict):
        # `subjective` may be the six-subsection object; every other section is
        # plain text. Rendering it through the shared formatter is what keeps the
        # presentation sheet from showing a raw dict repr.
        bodies = [
            (_PANEL_LABELS[key],
             format_soap_subjective(note.get(key)) if key == "subjective"
             else str(note.get(key) or "").strip())
            for key in _PANEL_ORDER
        ]
        return [(label, body) for label, body in bodies if body]

    text = str(note or "").strip()
    if not text:
        return []
    sections = soap_sections(text)
    if sections:
        return [(_PANEL_LABELS[key], sections[key])
                for key in _PANEL_ORDER if key in sections]
    return [(None, text)]
