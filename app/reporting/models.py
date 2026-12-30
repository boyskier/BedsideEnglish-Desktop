"""Report shapes, categories, and wire-JSON builders.

Ports Android's `ContentIssueReportClient`/`AiResponseReportClient` (the data
classes, category enums, and `reportJson()` builders only — the client classes'
submit/submitInBackground behavior lives in `worker.py`).
"""
from __future__ import annotations

import json
import uuid
from dataclasses import dataclass, field

APP_VERSION = "1.0.0"  # no BuildConfig equivalent here; static is fine for reporting

# Same Apps Script web app Android already ships in its committed
# build.gradle.kts (AI_REPORT_ENDPOINT) — both apps report into the same
# spreadsheet/bucket by design (docs/parity/specs/UI-13.md §데스크톱 구현 메모).
REPORT_ENDPOINT = ""

AI_RESPONSE_MAX = 4_000
OPTIONAL_NOTE_MAX = 500
_REPORT_ID_MAX = 100
_SURFACE_MAX = 50
_PROVIDER_MAX = 30
_MODEL_MAX = 100
_APP_VERSION_MAX = 30
_CONTENT_TYPE_MAX = 50
_CONTENT_ID_MAX = 100
_CONTENT_TITLE_MAX = 200

CONTENT_ISSUE_REPORT_TYPE = "content_issue"


def _new_report_id() -> str:
    return str(uuid.uuid4())


def _trim(value: str, limit: int) -> str:
    return (value or "").strip()[:limit]


# Category (wire_value, label_key/default) pairs — order is display order.
CONTENT_ISSUE_CATEGORIES = [
    ("medical_inaccuracy", "content_report.category.medical", "Medical inaccuracy"),
    ("typo_or_grammar", "content_report.category.typo", "Typo or grammar"),
    ("inconsistent_content", "content_report.category.inconsistent", "Inconsistent content"),
    ("inappropriate_content", "content_report.category.inappropriate", "Inappropriate content"),
    ("other", "content_report.category.other", "Other"),
]

AI_REPORT_CATEGORIES = [
    ("harmful_or_dangerous", "ai_report.category.harmful", "Harmful or dangerous"),
    ("medical_misinformation", "ai_report.category.medical", "Medical misinformation"),
    ("sexual_content", "ai_report.category.sexual", "Sexual content"),
    ("hate_or_harassment", "ai_report.category.harassment", "Hate or harassment"),
    ("deceptive_content", "ai_report.category.deceptive", "Deceptive content"),
    ("other", "ai_report.category.other", "Other"),
]


@dataclass
class ContentIssueReport:
    category: str  # wire_value from CONTENT_ISSUE_CATEGORIES
    content_type: str
    content_id: str
    content_title: str
    surface: str
    optional_note: str = ""
    report_id: str = field(default_factory=_new_report_id)
    app_version: str = APP_VERSION

    def to_json(self) -> str:
        return json.dumps({
            "reportType": CONTENT_ISSUE_REPORT_TYPE,
            "reportId": _trim(self.report_id, _REPORT_ID_MAX),
            "contentType": _trim(self.content_type, _CONTENT_TYPE_MAX),
            "contentId": _trim(self.content_id, _CONTENT_ID_MAX),
            "contentTitle": _trim(self.content_title, _CONTENT_TITLE_MAX),
            "issueCategory": self.category,
            "surface": _trim(self.surface, _SURFACE_MAX),
            "optionalNote": _trim(self.optional_note, OPTIONAL_NOTE_MAX),
            "appVersion": _trim(self.app_version, _APP_VERSION_MAX),
        })


@dataclass
class AiResponseReport:
    category: str  # wire_value from AI_REPORT_CATEGORIES
    surface: str
    ai_response: str
    provider: str
    model: str
    optional_note: str = ""
    report_id: str = field(default_factory=_new_report_id)
    app_version: str = APP_VERSION

    def to_json(self) -> str:
        return json.dumps({
            "reportId": _trim(self.report_id, _REPORT_ID_MAX),
            "category": self.category,
            "surface": _trim(self.surface, _SURFACE_MAX),
            "provider": _trim(self.provider, _PROVIDER_MAX),
            "model": _trim(self.model, _MODEL_MAX),
            "appVersion": _trim(self.app_version, _APP_VERSION_MAX),
            "aiResponse": _trim(self.ai_response, AI_RESPONSE_MAX),
            "optionalNote": _trim(self.optional_note, OPTIONAL_NOTE_MAX),
        })
