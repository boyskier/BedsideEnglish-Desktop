# MedVoiceTrainer

[![Latest release](https://img.shields.io/github/v/release/boyskier/BedsideEnglish-Desktop)](https://github.com/boyskier/BedsideEnglish-Desktop/releases/latest)
[![Tests](https://github.com/boyskier/BedsideEnglish-Desktop/actions/workflows/tests.yml/badge.svg)](https://github.com/boyskier/BedsideEnglish-Desktop/actions/workflows/tests.yml)
[![License: MIT](https://img.shields.io/badge/License-MIT-yellow.svg)](LICENSE)

> **Real-time voice AI practice for clinical English and unscripted everyday life — from OSCE/OET to fast, unfamiliar real-world conversations.**

International Medical Graduates (IMGs) and medical students preparing for clinical exams (OSCE, OET) or the US residency match often struggle to find realistic, structured spoken English practice. **MedVoiceTrainer** is a state-of-the-art desktop application that simulates real patient encounters, clinical handovers, and residency interviews. Using advanced voice AI and a pluggable LLM backend, it provides instant rubric-scored feedback, objective fluency metrics, Socratic debriefing, pronunciation coaching, and spaced-repetition error tracking.

---

## 🌟 Key Features

| Component / Feature | Description |
| :--- | :--- |
| **Exam & Diagnostic** | 10-minute baseline clinical diagnostic exam mapping to CEFR levels (C1, B2+, B1-B2, A2-B1) + formal OSCE, OET, residency, and ward round mock exams. |
| **Score Reliability Badge** | Deterministic score calibration providing High/Medium/Low confidence feedback badges based on user word count and checklist evidence. |
| **Daily Mission** | Adaptive 5-minute daily challenges customized based on your diagnostic profile, pending reviews, or weaker score dimensions. |
| **Patient Encounters** | Clinical history-taking, counseling, and drills (including Foundations, Skill Drills like sequential KO→EN interpreting, and spaced repetition). |
| **Live History Coverage Tracker** | Real-time open-book checklist during history-taking that highlights covered and uncovered clinical domains as you speak. |
| **Lecture Teach-back** | Paste lectures or fetch YouTube transcripts, condense them via AI, choose a listener (Classmate, Tutor, Oral Exam Professor), and explain the material aloud (Feynman technique). |
| **Residency Interviews** | 11 scenarios covering Behavioral (STAR format), Clinical reasoning, and IMG-specific questions with a reactive Program Director. |
| **Free English Lounge** | Informal conversation, debates, and article discussions (extractable from YouTube) without typical clinical time pressure. |
| **Real-life Survival English** | 200 composable everyday situations plus rapid-fire and surprise modes. Train across 15 best-effort accent profiles, connected/soft/fast delivery, rotating voices, ear-only hidden transcripts, and deterministic pitch-preserving playback from 0.5× to 2.5×. Least-practised scenes and unseen variants are prioritized. |
| **Listening Lab** | 16 adaptive exact-detail drills for names, numbers, times, prices, and directions. Gemini TTS can vary prompted accent, pace, and voice; reproducible cafe/transit/hallway/phone effects, clean/slow replay, first-pass scoring, repair tracking, local validation ratings, and spaced review make comprehension measurable. |
| **Context-aware continuation help** | Click **`💡 Help me continue`** for one rule-based next question: it follows up the patient's latest answer first, then continues from the current interview phase without getting trapped by a missed earlier keyword. |
| **Objective Fluency Metrics** | Measures Speech Rate (WPM), Filler Word Density (um/uh count), and average turn lengths, mapping them to OSCE/residency target scores. |
| **L1 Interference Chart** | Automatically categorizes and counts grammatical slips (Articles, Plurals, Verb tenses, Konglish, Prepositions, etc.) to trace your first language's influence. |
| **Mistake Genome** | Learner-friendly rollup of recurring error categories, weighted by frequency and lapse count, showing your personal error profile at a glance. |
| **Multi-Engine TTS Shadowing** | Dynamically rewrites weak utterances into senior-attending-level phrasing. Listen via Windows, OpenAI, or Gemini TTS, then imitate them. |
| **Audio Pronunciation Analysis** | Optional post-session analysis sends your buffered mic audio to Gemini for L1-specific accent and pronunciation coaching (e.g., r/l confusion, final consonant release for Korean speakers). |
| **Error SRS Tracker** | Tagged corrections automatically flow into a local Spaced Repetition System with Fuzzy Identity matching, scheduling review quizzes in **"Practice My Mistakes"** mode. |
| **Attending Presentation** | Bridge the gap between clinical history and presentation. Chain a past encounter to an oral presentation session with an attending physician. |
| **OET Layman Vocab Dashboard** | Tracks your transcripts against the OET wordlist, highlighting jargon vs. layman equivalents (e.g. *syncope* → *fainting*). |
| **Progressive Disclosure UI** | New users start with four core tabs (Dashboard · Patient Encounter · Survival English · Session History). The remaining specialized medical modes unlock automatically after the first completed session. |
| **In-App Help Wiki** | A fully integrated, multilingual Help window with a Treeview TOC sidebar, full-text search, and language switching — always accessible via **Help → User Guide & Wiki**. |
| **UI Localization (i18n)** | Full multilingual interface supporting English, Korean, Spanish, Mandarin Chinese, Arabic, Hindi/Urdu, Portuguese, and Tagalog. |
| **First-Run Onboarding** | Welcome setup wizard with language picker, API key entry, and anonymous telemetry consent. Fully localizable so non-English users are not blocked. |
| **Anonymous Telemetry (opt-out)** | Privacy-preserving usage counters (no audio, no transcripts, no text). A complete no-op until the maintainer configures an endpoint. |
| **Google Gemini Native Setup** | Fully operational on a single Google Gemini API key for both real-time voice (Gemini Live) and post-session feedback. |

---

## 🔄 The MedVoiceTrainer Learning Flywheel

This architecture is built around a closed-loop learning model:

```mermaid
graph TD
    A[Start Session: Encounter/Teach-back] -->|Acoustic stream| B(Voice AI Client: Gemini / OpenAI)
    B -->|Transcripts & Audio| C{Session Finished}
    C -->|Self-Assessment Sliders| D[Post-Session Analysis Engine]
    D -->|Fluency Metrics / WPM / SOAP Note| E[Detailed Feedback Window]
    D -->|Pronunciation audio buffer| P[Pronunciation Engine: L1 Accent Analysis]
    D -->|Attending presentation chained| H[Attending Case Presentation]
    D -->|Targeted corrections| F[SRS Error Tracker & Mistake Genome]
    F -->|Fuzzy Identity check| G[Practice My Mistakes / Review Quizzes]
    G -->|Mastery upgrade| A
```

---

## ⬇️ Download (Windows)

**[Download the latest version](https://github.com/boyskier/BedsideEnglish-Desktop/releases/latest)** — no Python install required.

1. Download `MedVoiceTrainer-windows.zip` from the Releases page above and unzip it anywhere.
2. Run `MedVoiceTrainer.exe`.
3. Windows SmartScreen will likely warn about an unrecognized app (the executable isn't code-signed). Click **More info → Run anyway**.
4. On first launch, the onboarding wizard walks you through picking a language and entering a free [Google Gemini API key](https://aistudio.google.com) — that single key covers both real-time voice and feedback analysis.

New builds are published automatically by GitHub Actions whenever a version tag is pushed — see the [Releases page](https://github.com/boyskier/BedsideEnglish-Desktop/releases) for release notes and older versions.

---

## 🚀 Quick Start (Running from Source)

Prefer to run from source, or need macOS/Linux? Use this path instead of the prebuilt `.exe`.

### 📋 Prerequisites

- **Python 3.11+**
- **API Keys**:
  - [Google Gemini API Key](https://aistudio.google.com) (**Highly Recommended** — A single key handles both real-time voice and post-session analysis).
  - *Optional*: [Anthropic Claude](https://console.anthropic.com) (for premium post-session analysis) and [OpenAI](https://platform.openai.com) (for Realtime voice and analysis).

### 🛠️ Easy Execution

#### On Windows:
Double-click `run.bat` to run the application using a virtual environment (`.venv`) if it exists, or fall back to system Python.

#### Running from Source:
```bash
pip install -r requirements.txt
python main.py
```

#### Launching in Dev Mode (No API keys or Microphone needed):
```bash
python main.py --dev
# or on Windows:
run_dev.bat
```

### 📦 Building Your Own Standalone Executable
Double-click **`build.bat`**. This automated script:
1. Creates a local virtual environment (`.venv`).
2. Installs requirements.
3. Runs the test suite via `pytest`.
4. Packages the application into a standalone folder using `PyInstaller`.
5. Prepares clean `.env` template and copies case files into the distribution directory (`dist/MedVoiceTrainer/`).

---

## 📚 Documentation

Internal developer docs are indexed in [`docs/README.md`](docs/README.md); end-user guides are [`USER_GUIDE_EN.md`](USER_GUIDE_EN.md) / [`USER_GUIDE_KO.md`](USER_GUIDE_KO.md). Product site: <https://bedsideenglish.com/>.

---

## 📂 Project Structure

```
MedVoiceTrainer/
├── main.py                    # Entry point; parses arguments (e.g., --dev)
├── config.py                  # PyInstaller-safe path resolving, app constants, SRS tunables
├── build.bat                  # One-click virtual environment builder & packager
├── run.bat                    # Virtual environment loader and runner
├── run_dev.bat                # Dev mode launcher (no API keys / mic required)
├── requirements.txt           # Main dependency declarations
├── .env                       # Stored API keys (auto-written by preferences window)
├── USER_GUIDE_KO.md           # Premium guide in Korean (targeted for Korean IMGs/students)
├── USER_GUIDE_EN.md           # Premium guide in English
├── docs/                      # Developer docs index (docs/README.md), parity ledger/specs, legacy archive
│
├── app/
│   ├── api_keys.py            # API key loading, validation, and .env persistence
│   ├── telemetry.py           # Privacy-preserving anonymous usage counters (opt-out)
│   ├── updates.py             # Silent background GitHub release checker
│   │
│   ├── i18n/                  # UI localization (Phase 0)
│   │   ├── __init__.py        # t() helper, get_language(), language switching
│   │   └── locales/           # Locale JSON files (en is built-in fallback)
│   │       ├── ko.json        # Korean (reviewed)
│   │       ├── es.json        # Spanish
│   │       ├── zh.json        # Mandarin Chinese
│   │       ├── ar.json        # Arabic
│   │       ├── hi.json        # Hindi/Urdu
│   │       ├── pt.json        # Portuguese
│   │       └── tl.json        # Tagalog
│   │
│   ├── ui/                    # Tkinter layouts, widgets, and windows
│   │   ├── main_window.py     # Main container; progressive tab disclosure, menu bar
│   │   ├── theme.py           # Centralized brand palette & ttk style engine
│   │   ├── widgets.py         # Shared reusable widgets (ScrollableFrame, etc.)
│   │   ├── coach.py           # First-run guidance, hover tooltips, re-openable "How it works" tour
│   │   ├── checkin_prompt.py  # Confidence micro check-in (every 5 sessions)
│   │   ├── session_base.py    # Common voice session loops, audio streaming, checklist controls
│   │   ├── dashboard_tab.py   # Streak, OET lay terms, error clusters, longitudinal trend charts
│   │   ├── exam_tab.py        # Diagnostic baselines, OSCE/OET mock exams, ward rounds
│   │   ├── encounter_tab.py   # Patient history-taking tab (Foundations / Drills / Mistakes)
│   │   ├── teachback_tab.py   # Lecture teach-back tab (Feynman mode, YouTube extract, condenses)
│   │   ├── interview_tab.py   # Residency interview tab (Behavioral / Clinical / IMG)
│   │   ├── lounge_tab.py      # Free English Lounge tab (Debates, articles)
│   │   ├── survival_tab.py    # Random real-life conversation + listening controls
│   │   ├── listening_lab_window.py # Exact-detail adaptive listening micro-drills
│   │   ├── custom_tab.py      # Prompt builder & rubric configurator
│   │   ├── history_tab.py     # Session histories, longitudinal charts, attending presentation trigger
│   │   ├── help_window.py     # In-app Help Wiki (multilingual, searchable, TOC sidebar)
│   │   ├── onboarding_window.py # First-run wizard (multilingual, API keys, telemetry consent)
│   │   ├── preferences_window.py # Audio configuration, device tests, backends, TTS options
│   │   ├── feedback_window.py # Scored report cards (Scores, Fluency, Checklists, SOAP, Shadowing TTS)
│   │   ├── debrief_window.py  # Pluggable Socratic AI Tutor window
│   │   └── error_tracker_window.py # Spaced Repetition checklist database
│   │
│   ├── voice/                 # Low-latency duplex voice implementations
│   │   ├── base_client.py     # Interface declarations
│   │   ├── gemini_client.py   # Gemini Live native-audio client (Default)
│   │   ├── openai_client.py   # OpenAI Realtime WebSockets
│   │   ├── mock_client.py     # Developer mock server
│   │   ├── factory.py         # Client instantiation logic
│   │   ├── capabilities.py    # Provider guarantees and speed plans
│   │   ├── speed_control.py   # Streaming/complete-turn pitch-preserving WSOLA
│   │   ├── audio_effects.py   # Reproducible listening environments + limiter
│   │   └── audio_io.py        # sounddevice wrappers (mic-in, speaker-out, levels)
│   │
│   ├── analysis/              # Back-end intelligence
│   │   ├── feedback_engine.py # Invokes feedback analyzers (Claude, Gemini, GPT-4o, Demo)
│   │   ├── analysis_providers.py # Specific provider call integrations
│   │   ├── prompt_builder.py  # Prompt generation templates (checklists, Socratic AI)
│   │   ├── exam_mode.py       # Formal mock exam profiles and custom instructions
│   │   ├── daily_mission.py   # Adaptive 5-min challenge generation
│   │   ├── learning_roadmap.py # Dashboard prioritized roadmap construction
│   │   ├── guided_path.py     # Beginner guided path: clinical survival English steps
│   │   ├── diagnostic.py      # Diagnostics analysis and CEFR-level scoring
│   │   ├── l1_stats.py        # Error L1-interference categorization
│   │   ├── mistake_genome.py  # Frequency-weighted error category rollup for learners
│   │   ├── scoring_calibration.py # Deterministic score confidence badge calibration
│   │   ├── intelligibility.py # Jargon density and pause coaching
│   │   ├── shadowing_engine.py # Attending rephrasings and TTS speech engines
│   │   ├── pronunciation_engine.py # Audio-based L1 accent analysis via Gemini
│   │   ├── coverage.py        # Live history-domain coverage and hint ranking
│   │   ├── phase_tracker.py   # Rule-based interview phase navigation
│   │   ├── interview_rules.py # Shared ASR-tolerant clinical intent rules
│   │   ├── presentation_builder.py # Case presentation chaining templates
│   │   ├── survival_composer.py # Compatible roles/personas/goals/twists per session
│   │   ├── listening_drill.py # Exact-detail scoring, adaptive routing, Gemini TTS/cache
│   │   ├── review_builder.py  # Builds personalised "Practice My Mistakes" sessions
│   │   ├── teachback.py       # Lecture Teach-back personas and condensing logic
│   │   ├── vocabulary_tracker.py # OET layman vocabulary coverage calculator
│   │   ├── progress_report.py # Evidence-of-improvement helpers
│   │   ├── cost_tracker.py    # Token usage pricing reports (.txt)
│   │   ├── fluency_metrics.py # Computes WPM, hesitation rates, verbal densities
│   │   ├── error_identity.py  # Jaccard + SequenceMatcher fuzzy matcher
│   │   └── srs_engine.py      # Spaced repetition scheduler
│   │
│   ├── export/                # Shared data exporters
│   │   ├── anki_exporter.py   # APKG deck packer
│   │   ├── docx_exporter.py   # Word report renderer
│   │   └── share_report.py    # De-identified social/study sharing card builder
│   │
│   ├── utils/                 # Utility scripts
│   │   └── youtube.py         # YouTube video transcript fetchers
│   │
│   └── db/
│       ├── database.py        # SQLite initializing with WAL and backups
│       ├── queries.py         # General DB operations
│       └── listening_queries.py # Listening attempts, ratings, review intervals
│
├── data/                      # User-editable data resources (placed next to built .exe)
│   ├── cases/                 # Scenario sets (cardio, neuro, gi, pulm, drills, lounge, teachback)
│   ├── eval/                  # Scored rubric files (history_taking, teachback, lounge, etc.)
│   ├── interview_banks/       # Residency interview question banks
│   ├── custom/                # User-authored custom scenarios
│   ├── foundations_phrases.json # Phrase helpers for beginners
│   ├── history_domains.json   # Base medical history domains
│   ├── listening_drills.json  # Detail-bearing real-life listening bank
│   └── oet_wordlist.json      # OET-compliant lay terms dataset
│
└── tests/                     # Thorough regression test coverage
```

---

## 🎛️ Detailed Look at Advanced Workflows

### 1. Spaced Repetition (SRS) Error Tracker with Fuzzy Identity
Spoken English varies from session to session. To prevent the same mistake from being logged repeatedly under slightly different wordings (e.g. *"I give pain killer"* vs. *"I'll give pain killer"*), MedVoiceTrainer runs a local **Fuzzy Identity Check** combining:
- **Jaccard Token-Set Similarity**: Robust to word insertions and re-ordering.
- **SequenceMatcher String Edit Ratio**: Captures morphological shifts and minor spelling mistakes.

Matched errors are scheduled for review using a SuperMemo-style spaced interval algorithm. Review sessions (**"Practice My Mistakes"**) quiz students dynamically, prompting them to say the corrected phrases aloud. A successful recitation upgrades their progress streak toward **Mastery**.

### 2. Mistake Genome
Every error in the SRS tracker carries a category tag (Articles, Plurals, Verb Tense, Prepositions, Register, etc.). The **Mistake Genome** module aggregates these into a frequency-weighted error profile — weighting categories by how often they reappear and how many times they've been forgotten — so learners see exactly where their L1 interference is strongest.

### 3. Live History Coverage Tracker
During a patient encounter session, a real-time open-book checklist panel (optional, togglable) uses negation-aware keyword matching and regex patterns to tick off covered clinical domains (onset, severity, aggravating/relieving factors, associated symptoms, etc.) as you speak — no API calls, zero latency.

### 4. Lecture Teach-Back (Feynman Mode)
Active recall via teaching is one of the most effective study methods. 
1. Paste text from lecture slides, copy study outlines, or paste a YouTube URL and click **`🎬 Fetch YT transcript`**.
2. If the text is long, click **`✨ Condense (my API key)`** (direct API call) or **`📋 Copy prompt for my AI`** (free workaround via your external ChatGPT/Claude subscriptions) to compress the materials into a standard 500-word outline.
3. Select a Listener persona:
   - **Oral Exam Professor (viva)**: Probes with increasingly difficult "why" and "what-if" questions based on your lecture.
   - **Confused Classmate**: Asks simple questions requiring plain explanations.
   - **Friendly Tutor**: Scaffolds you gently when you stutter or miss concepts.
4. Explain the lecture into the mic. The AI responds and critiques you based on your teaching materials.

### 5. Case Presentation to Attending (Presentation Prep)
In medical school and residency, presenting a patient case to the senior attending is a daily challenge. MedVoiceTrainer allows you to chain a completed **Patient Encounter** session:
1. Complete a standard history-taking session in **Patient Encounter** tab.
2. Go to **Session History** (or History tab), select that session, and click **`📋 Present Case`**.
3. This transfers the patient details into a new presentation session. The AI Attending will open the conversation by saying: *"Please present the patient from Room 4."*
4. You deliver your structured oral presentation (SBAR / SOAP format), and the attending probes with diagnostic reasoning, clinical planning, and emergency questions.

### 6. Audio Pronunciation Analysis
When enabled in Preferences, MedVoiceTrainer buffers your mic audio (up to ~3 minutes at 16 kHz PCM16) and sends it to **Gemini 2.0 Flash** alongside your session transcript. The engine focuses on L1-specific patterns:
- **Korean**: r/l confusion, f/p substitution, th→d/t, final-consonant vowel insertion, wrong syllable stress
- **Mandarin**: final consonant dropping, l/n confusion, tone-based stress transfer
- **Spanish**: epenthetic vowel before s+consonant, b/v conflation, vowel reduction
Corrections feed directly into the SRS loop — no separate workflow needed.

---

## 📊 Estimated Running Costs

MedVoiceTrainer is highly cost-optimized. Running on a Google Gemini-Only setup makes practice incredibly affordable.

| Backend / Activity | Cost Model | Avg. 5-Min Session |
| :--- | :--- | :--- |
| **Google Gemini (Live Voice + Analysis)** | $0.075 / 1M input + $0.30 / 1M output | **<$0.001** (Fraction of a cent!) |
| **Anthropic Claude (Analysis Only)** | $3.00 / 1M input + $15.00 / 1M output | **~$0.02 - $0.05** (Claude Haiku/Sonnet) |
| **OpenAI Realtime (Voice)** | $100.00 / 1M input + $200.00 / 1M output | **~$0.10 - $0.20** |

*All session costs are written immediately into `db/cost_reports/cost_report_*.txt` after analysis is completed.*

---

## 🛡️ License

This project is licensed under the MIT License - see the [LICENSE](LICENSE) file for details.
