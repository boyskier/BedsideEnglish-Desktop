import sys
import os

def get_base_dir() -> str:
    """Returns directory containing the exe (frozen) or this file (dev)."""
    if getattr(sys, 'frozen', False):
        return os.path.dirname(sys.executable)
    return os.path.dirname(os.path.abspath(__file__))

BASE_DIR = get_base_dir()
ENV_PATH = os.path.join(BASE_DIR, ".env")
DATA_DIR = os.path.join(BASE_DIR, "data")
DB_PATH = os.environ.get("MVT_DB_PATH", os.path.join(BASE_DIR, "db", "sessions.db"))
DB_BACKUP_DIR = os.path.join(BASE_DIR, "db", "backups")

CASES_DIR = os.path.join(DATA_DIR, "cases")
TEACHBACK_DIR = os.path.join(CASES_DIR, "teachback")
INTERVIEW_BANKS_DIR = os.path.join(DATA_DIR, "interview_banks")
EVAL_DIR = os.path.join(DATA_DIR, "eval")
CUSTOM_DIR = os.path.join(DATA_DIR, "custom")
FOUNDATIONS_PHRASES_PATH = os.path.join(DATA_DIR, "foundations_phrases.json")
HISTORY_DOMAINS_PATH = os.path.join(DATA_DIR, "history_domains.json")
SURVIVAL_SITUATIONS_PATH = os.path.join(DATA_DIR, "survival_situations.json")
SURVIVAL_PERSONAS_PATH = os.path.join(DATA_DIR, "survival_personas.json")
SURVIVAL_ROLES_PATH = os.path.join(DATA_DIR, "survival_roles.json")
SURVIVAL_GOALS_PATH = os.path.join(DATA_DIR, "survival_interaction_goals.json")
SURVIVAL_TWISTS_PATH = os.path.join(DATA_DIR, "survival_twists.json")
SURVIVAL_USER_STATES_PATH = os.path.join(DATA_DIR, "survival_user_states.json")
LISTENING_DRILLS_PATH = os.path.join(DATA_DIR, "listening_drills.json")
LISTENING_AUDIO_CACHE_DIR = os.path.join(DATA_DIR, "listening_audio_cache")

# Mirrored from the Android upstream (docs/parity/PARITY_LEDGER.md, Phase 1).
GUIDES_DIR = os.path.join(DATA_DIR, "guides")                              # CON-10
EVERYDAY_PHRASES_PATH = os.path.join(DATA_DIR, "everyday_phrases.json")    # CON-07
SURVIVAL_TRANSITIONS_PATH = os.path.join(DATA_DIR, "survival_transitions.json")  # CON-06

# Coaching tracks that reuse the encounter schema but are not body systems.
CASE_COACHING_TRACKS = ["foundations", "drills", "chart_drills"]

# The 25 body-system folders under data/cases/. Mirrored from the Android
# upstream (ENCOUNTER_SYSTEM_LABELS in ui/screens/PracticeScreen.kt) so both
# apps offer the same catalogue; see docs/parity/PARITY_LEDGER.md CON-01.
# Case folders NOT listed here have their own tabs: lounge, teachback,
# follow_up (LOG-10/UI-09), team_communication (UI-10).
CASE_BODY_SYSTEMS = [
    "cardio", "gi", "pulm", "endo", "nephro", "hemato", "rheum", "id",
    "allergy", "neuro", "em", "gs", "ortho", "ns", "cs", "ps", "urology",
    "obgyn", "peds", "psych", "derm", "opht", "ent", "pmr", "fm",
]

CASE_SYSTEMS = CASE_COACHING_TRACKS + CASE_BODY_SYSTEMS

# Broad specialty families for the encounter picker's drill-down. Systems that
# genuinely straddle families (Emergency Medicine, OB/GYN, ENT) appear under
# more than one category on purpose, matching the Android product decision.
CASE_SYSTEM_CATEGORIES = [
    ("Internal Medicine", ["cardio", "gi", "pulm", "endo", "nephro", "hemato",
                           "rheum", "id", "allergy", "neuro", "em"]),
    ("Surgery", ["gs", "ortho", "ns", "cs", "ps", "urology", "obgyn", "ent", "em"]),
    ("Primary & Community", ["fm", "peds", "psych", "derm", "opht", "pmr",
                             "obgyn", "ent"]),
]

# The learner's first language (L1). Drives L1-interference-aware analysis
# feedback and which L1-specific drills are offered. A fresh install starts at
# "Other" rather than silently classifying every learner as Korean; onboarding
# provisionally follows a matching UI-language choice until the learner picks.
NATIVE_LANGUAGES = {
    "ko": "한국어 (Korean)",
    "zh": "中文 (Mandarin Chinese)",
    "es": "Español (Spanish)",
    "ar": "العربية (Arabic)",
    "hi": "हिन्दी / اردو (Hindi/Urdu)",
    "tl": "Filipino / Tagalog",
    "pt": "Português (Portuguese)",
    "other": "Other / not listed",
}
DEFAULT_NATIVE_LANGUAGE = "other"


def native_language_name(code: str) -> str:
    """Human-readable language name for an L1 code (falls back to the code)."""
    return NATIVE_LANGUAGES.get(code, code)


# ── UI localization (Phase 0) ─────────────────────────────────────────────────
# Languages the *interface itself* can be displayed in. This is distinct from
# NATIVE_LANGUAGES (which only drives L1-interference analysis): a learner whose
# English is still shaky should not be blocked by an English-only UI. Names are
# written in each language's own script (endonyms) so they're recognizable in a
# picker regardless of the current UI language. English is always available and
# is the built-in fallback for any string a locale file hasn't translated yet.
UI_LANGUAGES = {
    "en": "English",
    "ko": "한국어",
    "es": "Español · beta",
    "zh": "中文 · beta",
    "ar": "العربية · beta",
    "hi": "हिन्दी / اردو · beta",
    "pt": "Português · beta",
    "tl": "Filipino · beta",
}
DEFAULT_UI_LANGUAGE = "en"
# Languages whose locale file is reviewed by a native speaker and safe to expose
# as "complete". Others still load (English fills any gap) but are flagged as
# in-progress in the picker. Update as translations are reviewed.
UI_LANGUAGES_REVIEWED = {"en", "ko"}


# ── Anonymous usage telemetry (Phase 0) ───────────────────────────────────────
# Privacy-preserving and fully optional. NO audio, NO transcripts, NO API keys,
# NO free text ever leaves the device — only coarse counters (event name, app
# version, OS, UI/native language, country-from-locale, session mode/duration,
# rounded average score). See app/telemetry.py for the exact payload.
#
# Telemetry is a complete NO-OP until BOTH an endpoint and a write key are
# configured below (or via the matching env vars). The maintainer fills these in
# once, just before public release — see DESIGN_GROWTH.md → "Human action
# backlog". Until then the app collects nothing and makes zero network calls,
# so reviewers and the maintainer's own dogfooding never emit data.
TELEMETRY_ENDPOINT = os.environ.get("MVT_TELEMETRY_ENDPOINT", "")  # e.g. https://us.i.posthog.com/capture/
TELEMETRY_API_KEY = os.environ.get("MVT_TELEMETRY_KEY", "")        # PostHog project key (public, write-only)
# An absent choice is not consent. Brand-new users start with telemetry OFF and
# may explicitly opt in from onboarding or Preferences.
TELEMETRY_DEFAULT_CONSENT = "denied"


# ── Distribution / in-app updates (Phase 2) ───────────────────────────────────
# GitHub "owner/repo" the in-app updater checks for a newer release. Empty by
# default, so update checks are a COMPLETE NO-OP (no network call) until the
# maintainer fills this in — see DESIGN_GROWTH.md → "Human action backlog". It
# also feeds the landing page / "Check for Updates" menu with the releases URL.
GITHUB_REPO = os.environ.get("MVT_GITHUB_REPO", "boyskier/BedsideEnglish-Desktop")  # e.g. "username/MedVoiceTrainer"

APP_VERSION = "1.0.0"
APP_TITLE = "MedVoiceTrainer"
WINDOW_SIZE = "1200x780"
FEEDBACK_WINDOW_SIZE = "980x720"
PREFS_WINDOW_SIZE = "480x360"

QUEUE_POLL_MS = 100
MAX_DB_BACKUPS = 20

VOICE_BACKENDS = ["gemini", "openai"]
DEFAULT_VOICE_BACKEND = "gemini"

# Post-session analysis (feedback) can run on any of these providers — the user
# only needs the one API key they already have. Real-time voice is unaffected.
FEEDBACK_BACKENDS = ["gemini", "claude", "openai"]
DEFAULT_FEEDBACK_BACKEND = "gemini"

# ── Nursing track (Beta) ──────────────────────────────────────────────────────
# One switch for every Nursing-track entry point (practice tile, History filter).
# Android gates the same track with BuildConfig.NURSING_TRACK_ENABLED (debug on,
# release off until launch); the desktop ships it ON, labelled Beta. Force it
# either way with MVT_NURSING_TRACK=true|false — any other value is ignored, as
# with Android's strict NURSING_TRACK override. Read it through
# app.analysis.nursing_track.is_enabled().
def _strict_bool_env(name: str, default: bool) -> bool:
    value = os.environ.get(name, "").strip()
    if value == "true":
        return True
    if value == "false":
        return False
    return default


NURSING_TRACK_ENABLED = _strict_bool_env("MVT_NURSING_TRACK", True)
NURSING_TRACK_BETA = True

# ── Spaced-repetition error tracker (SRS) tunables ─────────────────────────────
# Days between reviews as the correct-streak grows (SM-2-lite ladder).
SRS_INTERVALS = [1, 3, 7, 14, 30]
# Consecutive correct reviews needed to graduate an item to 'mastered'.
SRS_MASTERY_STREAK = 3
# Min similarity (0..1) for a fresh correction to count as the SAME tracked
# mistake despite different phrasing. See app/analysis/error_identity.py.
SRS_MATCH_THRESHOLD = 0.82
# Consecutive sessions WITHOUT an item re-occurring that count as one implicit
# "correct" — credits errors the student quietly stopped making in real practice.
SRS_ABSENCE_PROMOTE_SESSIONS = 3
# Lapses (failed reviews) after which an item is flagged a 'leech' (stubborn).
SRS_LEECH_LAPSES = 4
