# Bedside English: Talk & Train — Desktop

**Public product name:** "Bedside English: Talk & Train" (internal codename: MedVoiceTrainer).

Desktop application for medical English speaking practice targeting Korean IMGs preparing for OSCE, OET, and US Internal Medicine residency match.

**Docs:** start at [`docs/README.md`](docs/README.md) — the index of current documents (case-field schema, survival guide, `docs/parity/` ledger/specs read by the parity gates) and the `docs/legacy/` archive rules. Archived growth/launch docs are no longer at the repo root.

## Project context
- Same product, two codebases in separate folders/repos: this **Desktop** app (Python/tkinter) and an **Android** app. The PC app was built first, then migrated to Android; **Android is currently ahead in features**.
- Distribution: **Google Play** (Android) + open source on **GitHub under MIT**.
- Repos: active development stays private in `BedsideEnglish-Desktop-Dev` (this) / `BedsideEnglish-Android-Dev`. Public releases are clean single-commit snapshots in `BedsideEnglish-Desktop` / `BedsideEnglish-Android`.
- Public snapshots exclude internal strategy/business docs. Never commit secrets (`.env`, API keys).

## Stack
- Python 3.11+ with tkinter (stdlib UI)
- `google-genai` — Gemini Live real-time voice, pronunciation analysis, and TTS
- `openai` — OpenAI Realtime API voice and TTS
- `anthropic` — Claude API post-session analysis
- `sounddevice` — audio I/O (NOT pyaudio/pygame)
- `python-docx`, `genanki`, `sqlite3`, `python-dotenv`, `matplotlib`, `youtube-transcript-api`, `pyttsx3`, `websockets`

## Run
```
python main.py          # normal mode
python main.py --dev    # mock/demo mode (no API calls, no audio hardware needed)
```

## Project layout
- `app/ui/` — all tkinter windows and tabs (main_window, session_base, dashboard_tab, exam_tab, encounter_tab, teachback_tab, interview_tab, lounge_tab, survival_tab, listening_lab_window, custom_tab, history_tab, onboarding_window, preferences_window, feedback_window, debrief_window, error_tracker_window; nursing_tab + nursing_scorecard_card for the Nursing track (Beta, `config.NURSING_TRACK_ENABLED`), free_talk_panel inside lounge_tab for Free Talk)
- `app/voice/` — VoiceClient abstraction + Gemini/OpenAI/Mock implementations & audio I/O (`audio_io.py`), `capabilities.py` (provider guarantees and speed plans), `speed_control.py` (pitch-preserving WSOLA), `audio_effects.py` (deterministic listening environments), and `dictation.py` (push-to-talk STT + reply TTS for the debrief's voice mode — deliberately STT + text model + TTS, not the realtime APIs)
- `app/analysis/` — LLM feedback engines, prompt builders, and metrics:
  - `feedback_engine.py`, `analysis_providers.py` — feedback analysis orchestration
  - `prompt_builder.py` — template prompts (checklists, score rubrics, Socratic AI)
  - `exam_mode.py` — scenario definitions for diagnostic baselines, OSCE, OET, residency, ward rounds
  - `daily_mission.py` — adaptive 5-minute leverage missions (SRS reviews or metric-specific weakness routing)
  - `learning_roadmap.py` — dashboard prioritizations for clinical English skill areas
  - `l1_stats.py` — native grammar interference categorization
  - `scoring_calibration.py` — deterministic confidence score calibration
  - `intelligibility.py` — jargon density and pause coaching
  - `shadowing_engine.py` — atteding-level rewrites and multi-engine TTS (Windows, Gemini, OpenAI)
  - `presentation_builder.py` — chains encounter transcripts to Attending Case Presentations
  - `listening_drill.py` — exact-detail scoring, adaptive selection, Gemini TTS generation/cache, and recorded-source loading
  - `error_identity.py`, `srs_engine.py` — fuzzy matching (Jaccard + SequenceMatcher) and spacing algorithms
  - `debrief_engine.py` — mines the tutor-debrief chat for corrections (→ SRS) and student commitments (→ `debrief_commitments`, checked by the next session's analysis)
- `app/export/` — docx, Anki exporters, and de-identified practice share cards
- `app/utils/` — YouTube transcription fetch helpers
- `app/db/` — SQLite initialization and query layer, including `listening_queries.py` for measurable attempts and review intervals
- `data/` — cases JSON, interview banks, evaluation rubrics, OET wordlist, Survival English v3 data, and `listening_drills.json` (lives next to exe)
- `db/` — sessions.db + backups

## Critical constraints
- DPI fix must be at top of main.py BEFORE any tkinter import
- All tkinter updates MUST happen in main thread via `root.after(100, poll_queue)`
- Voice runs in daemon thread with its own asyncio event loop
- All paths via `config.get_base_dir()` for PyInstaller compatibility
- Never lose transcript — persist each turn to DB as it arrives

## Data flow
1. Welcome onboarding wizard configures native language and API keys (first run only)
2. Dashboard suggests an adaptive Daily Mission or US Clinical English Roadmap steps
3. User selects case/scenario (Patient Encounter, Exam/Diagnostic, Teach-back, Interview, Lounge, Survival English, Custom)
4. VoiceClient streams audio bidirectionally in background thread; status events queue to UI
5. On session end: self-assessment dialog → feedback analysis (Gemini/Claude/OpenAI) → Feedback Window
6. Results saved to sessions.db; optional Socratic debriefing (typed or voice via STT/TTS), docx/Anki export, or Attending case presentation chaining
7. Debrief close runs an extraction pass: English slips → SRS error tracker; student commitments → `debrief_commitments`, injected into the next session's analysis prompt (kept/missed verdicts shown in the Feedback Window) and the dashboard Daily Mission

## Future work
- **Echo cancellation** — Microphone captures speaker output, causing the AI to hear itself. Recommend headphones for now. Real echo cancellation (WebRTC, spectral subtraction) would require passing captured audio through a DSP pipeline before sending to the API.

