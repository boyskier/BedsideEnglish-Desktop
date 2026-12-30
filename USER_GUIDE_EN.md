# MedVoiceTrainer User Guide

**Target Audience:** IMGs (International Medical Graduates), resident physicians, and medical students preparing for clinical communication exams (OSCE, OET) or the US residency match (Internal Medicine, Pediatrics, Surgery, etc.).

---

## 📌 Table of Contents

1. [API Key Setup and Configuration](#1-api-key-setup-and-configuration)
2. [Installation and Execution (Download or build.bat/run.bat)](#2-installation-and-execution-download-or-buildbatrunbat)
3. [First-Run Onboarding Flow](#3-first-run-onboarding-flow)
4. [UI Layout Overview (Sidebar Navigation & Progressive Disclosure)](#4-ui-layout-overview-sidebar-navigation--progressive-disclosure)
5. [Mastering the Dashboard](#5-mastering-the-dashboard)
6. [Exam & Diagnostic Mode](#6-exam-and-diagnostic-mode)
7. [Patient Encounters](#7-patient-encounters)
8. [Lecture Teach-back (Feynman Mode)](#8-lecture-teach-back-feynman-mode)
9. [Residency Interviews](#9-residency-interviews)
10. [Free English Lounge](#10-free-english-lounge)
10A. [Survival English — Real-life Listening & Speaking](#10a-survival-english--real-life-listening--speaking)
11. [Custom Scenarios](#11-custom-scenarios)
12. [Deconstructing the Feedback Window (Scores, Fluency, Checklists, SOAP, Corrections, Shadowing, Share Cards)](#12-deconstructing-the-feedback-window)
13. [Socratic AI Tutor Debriefing](#13-socratic-ai-tutor-debriefing)
14. [Spaced Repetition (SRS) Error Tracker & Fuzzy Identity](#14-spaced-repetition-srs-error-tracker--fuzzy-identity)
15. [Mistake Genome — Your Personal Error Profile](#15-mistake-genome--your-personal-error-profile)
16. [Audio Pronunciation Analysis](#16-audio-pronunciation-analysis)
17. [Attending Case Presentation Chaining](#17-attending-case-presentation-chaining)
18. [Anki Decks & Word Document Exports](#18-anki-decks--word-document-exports)
19. [In-App Help Wiki](#19-in-app-help-wiki)
20. [UI Language & Localization](#20-ui-language--localization)
21. [API Cost Reports & Preferences Configuration](#21-api-cost-reports--preferences-configuration)
22. [FAQ & Scoring Rubrics](#22-faq--scoring-rubrics)

---

## 1. API Key Setup and Configuration

MedVoiceTrainer integrates Google Gemini, Anthropic Claude, and OpenAI.

### 💡 Recommended Setup (Gemini-Only Mode)
You can run the **entire application (both real-time voice conversations and post-session analysis/debriefing) using just a single Google Gemini API key**. This is the fastest, most cost-effective, and simplest configuration.

| Service | Purpose | Required/Optional | Link |
| :--- | :--- | :--- | :--- |
| **Google (Gemini)** | Real-time Voice + Feedback Analysis | **Required (Single key setup)** | [aistudio.google.com](https://aistudio.google.com) |
| **Anthropic (Claude)** | Feedback Analysis (Alternative) | Optional (Gemini is default) | [console.anthropic.com](https://console.anthropic.com) |
| **OpenAI** | Real-time Voice + Feedback Analysis + Premium TTS | Optional alternative | [platform.openai.com](https://platform.openai.com) |

### API Key Entry
Open the `.env` file in the root directory in a text editor or configure keys inside the app via **Preferences** (which automatically writes to `.env`):
```env
GEMINI_API_KEY=AIza...your_key_here...
ANTHROPIC_API_KEY=sk-ant-... (optional)
OPENAI_API_KEY=sk-... (optional)
```

---

## 2. Installation and Execution (Download or build.bat/run.bat)

### Method A: Download the Prebuilt Executable (Recommended)
1. Go to the [Releases page](https://github.com/boyskier/BedsideEnglish-Desktop/releases/latest) and download `MedVoiceTrainer-windows.zip`.
2. Unzip it anywhere and run `MedVoiceTrainer.exe`.
3. Windows SmartScreen may warn that the app is unrecognized (it isn't code-signed) — click **More info → Run anyway**.
4. No Python installation needed.

### Method B: Standalone Compile via `build.bat` (Build from Source)
1. Open the project folder and double-click **`build.bat`**.
2. The script configures a virtual environment (`.venv`) and downloads required packages automatically.
3. It runs `pytest` to verify local code integrity and bundles the application using `PyInstaller`.
4. The executable will compile inside `dist/MedVoiceTrainer/MedVoiceTrainer.exe` and boot up immediately.

### Method C: Native Script Runner via `run.bat` (For Developers)
* Double-clicking **`run.bat`** starts the app directly from source using the virtual environment interpreter, allowing quick debugging and hot reloading without rebuild overheads.

### Developer Sandbox Mode (No API keys or Microphone required)
```bat
run_dev.bat
```
or from source:
```bat
python main.py --dev
```
* Bypasses network calls by supplying mock transcripts and feedback reports, allowing you to preview user interfaces for free. (Indicated by a red **[DEV MODE]** badge in the title bar).

---

## 3. First-Run Onboarding Flow

When launching MedVoiceTrainer for the very first time, it starts with an onboarding setup wizard to guide you through:

1. **Welcome Screen**: Introduces core app concepts and offers a **Try Demo Mode** button to load scripted local mock sessions without any API keys or mic configuration.
2. **Language Picker**: Pick the UI display language first (English, Korean, Spanish, Chinese, Arabic, Hindi, Portuguese, or Tagalog). The entire wizard immediately re-renders in the chosen language, so you're never blocked by an English-only setup.
3. **API Keys Entry**: Enter API keys (Google Gemini, Anthropic Claude, OpenAI) with a show/hide toggle. Keys are validated and activated immediately.
4. **Native Language & Privacy**: Pick your first language (Korean, Chinese, Spanish, Arabic, Hindi, Tagalog, Portuguese, or Other) to customize L1-interference grammar analyses. You also see the anonymous telemetry consent (one-click opt-out).

After onboarding, the app lands on the **Dashboard** tab, which shows the calm first-run intro and the single "Start Now" action.

---

## 4. UI Layout Overview (Sidebar Navigation & Progressive Disclosure)

### Progressive Disclosure — Calm First Screen
A brand-new user sees only the core screens in the left sidebar (Dashboard · Patient Encounter · Survival English · Session History). The specialized practice modes unlock automatically after you complete your **first session**. You can also unlock everything immediately with **＋ Show all modes** at the bottom of the sidebar.

### The main window

```
┌───────────────────────┬────────────────────────────────────────────────────────────┐
│ ⚕ MedVoiceTrainer     │  [Case search · Practice focus · Case · Difficulty]        │
│                       │  ▸ Options & practice aids                                 │
│ ⌂ Dashboard           │  ▶ Pre-session Checklist / Phrase Helper                   │
│ PRACTICE              │                                                            │
│   Patient Encounter   │  [Live transcript]                                         │
│   Exam & Diagnostic   │  AI partner (blue)  vs  You (green)                        │
│   Lecture Teach-back  │                                                            │
│   Residency Interview │                                                            │
│   Free English Lounge │  ● Start   ■ End & Analyze   Send turn [Space]   …         │
│   Survival English    │  ⏱ 00:00   turn state   🎤 mic status          AI speed ── │
│   Custom Scenario     │                                                            │
│   Team Communication  │                                                            │
│   Import a Conversation│                                                           │
│   Follow-up Visit     │                                                            │
│ PROGRESS              │                                                            │
│   Session History     │                                                            │
│ ───────────────────── │                                                            │
│ ★ My Mistakes         │                                                            │
│ Pronunciation Lab     │                                                            │
│ Say It                │                                                            │
│ ⚙ Preferences         │                                                            │
│ ? Help                │                                                            │
└───────────────────────┴────────────────────────────────────────────────────────────┘
```

While a session is running, the case-selection rows fold into a single **Now practicing** line so the transcript gets the room.

### Sidebar utilities (replacing the old menu bar)
- **My Mistakes**: the spaced-repetition error tracker (Practice drill + All Mistakes browser).
- **Pronunciation Lab** and **Say It**: focused speaking drills.
- **Preferences**: API keys, voices, language, text size, high contrast, dark mode.
- **Help**: How it works / Quick tour, **User Guide & Wiki** (this guide), Check for Updates…, About.

### Session History shortcuts
Double-click a session (or press Enter) to reopen its feedback. Right-click a session for every action — Retry Analysis, Present Case, exports, Move to Trash. File exports are also under **Export ▾**, and the Error Tracker, API Cost report and Trash are under **More ▾**.

---

## 5. Mastering the Dashboard

The **Dashboard** tab is your clinical-communication command center.

* **Practice Streak**: Displays consecutive active days (`🔥`) to encourage daily practice habit formation.
* **Core Metrics**:
  * **Sessions done**: Count of fully completed and analyzed sessions.
  * **Errors tracked**: Total mistakes logged in your personal database.
  * **Mastered**: Mistakes graduated and resolved via successful review quizzes.
  * **Due now**: Number of items scheduled for practice today based on SRS intervals.
  * **Stubborn**: Number of "Leeches" (errors slipped 3+ times consecutively).
* **TODAY'S 5-MINUTE CLINICAL MISSION**: Adaptive daily recommendation card (routes to SRS review, diagnostic, or targeted drills).
* **OET Layman Vocabulary Coverage**:
  * Tracks how often you replace complex medical jargon (e.g., *syncope*) with simple, patient-friendly terms (e.g., *fainting*).
  * Used terms are moved to **Recently Unlocked**, while unused expressions are queued under **Next Goals (Locked)**.
* **Mistake Genome Panel**: A weighted error-category bar chart showing your personal error profile (top 5 recurring categories by frequency × lapse weight). Hover over category labels for plain-language explanations.
* **Longitudinal Trends**:
  * Visualizes scores across the 5 domains (Grammar, Accuracy, Reasoning, Professionalism, Fluency) over your last 20 attempts.
  * **L1 Interference Chart**: Analyzes and ranks grammatical slips (Articles, Plural -s, Verb Tenses, Konglish/Literal translations) so you know exactly where native language interference is strongest.
* **US Clinical English Roadmap**:
  * Dynamically prioritizing and showing up to 4 focus skill areas (e.g., Clinical English Foundations, Plain-Language Explanations, Register Switching, Clinical Mediation, Clinical Survival English, Listening and Read-Back, SBAR Handovers, or IMG Interview English) depending on your lowest performance scores and due reviews.
* **Beginner Guided Path**: When you have fewer sessions, the dashboard shows a linear step-by-step path (Try Demo → Open and build rapport → Take a focused symptom history → Explain without jargon → ...) to gently introduce each practice surface in order.

---

## 6. Exam & Diagnostic Mode

The **Exam & Diagnostic** tab provides formal testing templates with rigid rule structures:

* **10-minute Baseline Clinical English Diagnostic**:
  - Greet the examiner and complete 4 short tasks (explaining a diagnosis to a patient, answering follow-up patient questions, delivering a 45-second SBAR handover, and answering one residency interview question).
  - Evaluates baseline grammar, fluency, lay vocabulary, SBAR structure, and repair strategies.
  - Automatically maps your average score to CEFR level classifications:
    - **Score >= 8.5**: C1 clinical communicator
    - **Score >= 7.2**: B2+ clinical communicator
    - **Score >= 6.0**: B1-B2 developing communicator
    - **Score < 6.0**: A2-B1 supported communicator
* **Mock Exam Types**:
  - **OSCE**: Mr. Hayes Chest Pain history taking (focused on ICE, red flags, empathy).
  - **OET Speaking**: Hypertension patient counseling roleplay.
  - **Residency**: US Internal Medicine Program Director mock interview.
  - **Ward Round**: 5-minute case presentation and diagnostic questioning for community-acquired pneumonia.
* **Exam Rules**:
  - AI stays strictly in character, asking one question at a time under pressure.
  - No rubrics, metrics, or numeric feedback are shared during the live audio feed.
  - The learner must end the session manually by saying they want to end.
* **Deterministic Score Reliability Badge**:
  - Calibrates confidence rating (**High**, **Medium**, or **Low**) based on:
    - **High**: Word count >= 180 and case checklist evidence rate >= 75%.
    - **Medium**: Word count >= 80 and case checklist evidence rate >= 50%.
    - **Low**: Word count < 80 (Short Transcript flag) or evidence rate < 50% (Limited Checklist Evidence flag).

---

## 7. Patient Encounters

Simulates bedside history-taking, counseling, and counseling scenarios.

### 7-1. Operational Sub-Modes
* **Foundations Mode**: Tailored for preclinical students or early IMGs. Ignores clinical reasoning/diagnostics and evaluates only **grammar, clinical vocabulary, rapport-building, and fluency**.
* **Skill Drills**: Targeted 3-4 turn exercises focusing on micro-competencies (e.g., NURSE empathy, plain language translation, handling curves, night shift handovers, and **KO→EN sequential medical interpreting**).
* **Practice My Mistakes**: Synthesizes an interactive audio quiz out of pending errors in your database. The AI Coach sets up fresh clinical situations that prompt you to produce the corrected form aloud, without revealing the answer.
* **Daily Mission**: An adaptive 5-minute daily challenge that routes you directly to either a Diagnostic Baseline (if new), an SRS Review (if errors are due), or specific drills targeting your weakest score domain (e.g. routes to plain-language drill for low medical accuracy, empathy drill for low professionalism).

### 7-2. Live History Coverage Tracker (Open-Book Checklist)
An optional collapsible panel that uses **flexible clinical-intent rules** to tick off covered domains in real time — no API calls, no latency. Domains include onset/duration, severity, character, radiation, separate aggravating and relieving factors, associated symptoms, ICE (Ideas, Concerns, Expectations), past medical history, medications, allergies, smoking, alcohol, home/work, family history, and more. Negative confirmation questions such as “You don't smoke, do you?” still count as covering the topic.

### 7-3. Context-aware continuation help (`💡 Help me continue`)
If you freeze, run out of questions, or lose the patient's context mid-session, click **💡 Help me continue** in the bottom control panel.
* It first looks for a natural follow-up to the patient's latest answer. Otherwise it suggests an uncovered item from the current interview phase, without getting trapped by one earlier phrase that speech recognition missed.
* The system message gives both the communication goal and a usable English model question. The tracker is entirely rule-based and makes no additional LLM call.
* A clear patient answer such as “I take metformin” can corroborate the medication phase even when the preceding learner transcript was garbled.
* In the Interview Phase Tracker, `✓` means enough evidence was detected, `•` means partly visited, and `?` means a later phase was reached without reliable transcript evidence for that earlier phase.

---

## 8. Lecture Teach-back (Feynman Mode)

Solidify medical lecture material by explaining it aloud to a responsive listener.

1. **Input Lecture**: Paste slides, type notes, or paste a YouTube lecture URL and click **`🎬 Fetch YT transcript`**.
2. **AI Condensation**: 
  * Long text risks overflowing context windows. Click **`✨ Condense (my API key)`** or **`📋 Copy prompt for my AI`** to compress the material into a standard 500-word structured outline. (Material over ~12,000 characters triggers a condensation recommendation.)
3. **Choose Listener Persona**:
  * **Oral Exam Professor (viva)**: Demanding but fair examiner. Challenges you with progressive, deep clinical "why" and "what-if" questions.
  * **Confused Classmate**: Needs simple definitions and lay explanations.
  * **Friendly Tutor**: Scaffolds your phrasing and guides you gently when you stutter.
4. **Teach**: Press **Start** and explain. The AI listener interrupts and asks relevant clarifying questions based *only* on the provided material.

---

## 9. Residency Interviews

Prepare for US residency matching or clinical program interviews.

* **Behavioral**: Focuses on STAR formatting (Situation, Task, Action, Result) responses.
* **Clinical**: Practices oral case presentations, managing ethics scenarios, and medical emergencies.
* **IMG-Specific**: Practice explaining visa sponsorship, gaps in CVs, and adapting to new medical systems.
* The AI Program Director opens with a formal question and probes into detail based on your responses.

---

## 10. Free English Lounge

A stress-free environment for general medical talk.

* **Scenarios**: Cover debates, article summaries, casual coffee chats, or managing office/nurse conflicts.
* **YouTube Ingest**: Fetch transcripts from current medical news videos on YouTube and debate/discuss them with the AI.

---

## 10A. Survival English — Real-life Listening & Speaking

Use this first-launch tab for ordinary, non-medical conversations that begin without warning.

* **Random / Surprise**: Pick a concrete scene or hide it until the AI's first line. The app prioritizes situations and composed variants you have not practised yet.
* **Rapid-fire small talk**: Answer specific everyday questions while the topic changes without warning.
* **Listening profiles**: Mix 15 best-effort accent profiles, five delivery styles, and a different backend-valid voice each session. Accent fidelity depends on the voice provider; it is not guaranteed.
* **Guaranteed audio speed**: Move the pitch-preserving playback slider from **0.5× to 2.5×**, even during a live session. OpenAI Realtime uses its documented server speed through 1.5× and local pitch-preserving processing only for the remaining multiplier. Gemini Live has no documented speed field, so incoming audio is pitch-preserving stretched locally behind a short low-latency jitter buffer. A change made during speech starts at the next turn.
* **Ear-only mode**: AI transcript turns stay hidden while the complete transcript is still saved for analysis. Use **Reveal last line** only when necessary.
* **Repair is a skill**: Phrases such as “Sorry?”, “Could you say that again?”, and confirming a name/number are rewarded rather than penalized.
* **Listening Lab**: Open it from this tab for short exact-detail tests. Listen before reading, commit names/numbers/times/prices/directions, then see item-level scoring. Accent and pace are TTS directions rather than guarantees; cafe, transit, hallway, and phone effects are deterministic. The app records first-pass accuracy, replays, transcript reveals, repair strategies, response time, and optional 1–5 realism/accent/naturalness ratings, then schedules weak material again.

For a critical limitations review and the next development phases, see `docs/legacy/records/REAL_LIFE_ENGLISH_AUDIT_AND_ROADMAP.md`.

---

## 11. Custom Scenarios

Author and save specialized roles or mock exams:
* **Scenario name**: Unique file handle.
* **Persona / Context**: System directive defining the AI's exact persona.
* **Eval template**: The rubric criteria template (e.g., SPIKES bad-news protocol).
* **Custom eval criteria**: Freeform instructions specifying key evaluation checkpoints.

---

## 12. Deconstructing the Feedback Window

Post-session feedback is displayed across 7 comprehensive tabs:

1. **Scores**:
   * Displays AI domain scores (0-10) side-by-side with your self-assessment.
   * If a score deviates by **2.0+ points**, a yellow **Reflection Prompt** appears, guiding you to evaluate the discrepancy.
2. **Fluency**:
   * **WPM (Words Per Minute)**: Calculates speech rate against the IMG targets (100-130 WPM).
   * **Filler words density**: Measures the frequency of `um`, `uh`, and `like`, advising you on using pauses instead.
3. **Checklist**:
   * Verifies case objectives. The **Evidence** column quotes exact transcript passages where the criteria were satisfied.
4. **SOAP Note**:
   * Formulates a comprehensive SOAP note from your interview, displayed side-by-side with the case's reference model SOAP note.
5. **Corrections**:
   * Pinpoints grammatical slips, word choice errors, and register mismatches.
   * Corrections are tagged by category (Articles, Verb Tense, Register, etc.) and feed directly into the SRS error tracker.
6. **Shadowing**:
   * Rewrites weak utterances into professional, attending-level clinical English.
   * Features **multi-engine TTS (Windows Native / OpenAI tts-1 / Gemini modality)** allowing you to listen, repeat, and train speech patterns.
7. **Summary**:
   * General qualitative summary, flashcard counts, and a **`Share Card`** button to export a clean, de-identified graphic practice card summarizing your metrics.

---

## 13. Socratic AI Tutor Debriefing

Click **Debrief with AI Tutor** at the bottom of your feedback report to engage with a Socratic mentor.

* **Socratic Dialogue**: Rather than feeding you answers, the AI tutor asks guiding questions (e.g., *"Why did you order a chest X-ray before evaluating cardiac markers?"*) to prompt critical reflection.
* **Persistent History**: Debrief transcripts are saved in the database, allowing you to return and resume discussions.

---

## 14. Spaced Repetition (SRS) Error Tracker & Fuzzy Identity

Errors are automatically stored and scheduled for review.

* **Fuzzy Identity Matching**:
  * Prevents duplicate logging of similar mistakes (e.g., *"check with the pharmacist"* and *"consult the pharmacist"*) using a local Jaccard similarity and SequenceMatcher algorithm.
  * Configurable threshold (default: 0.82). Items that cross a lapse threshold (default: 4) are flagged as **Stubborn / Leeches**.
* **Spaced Repetition (SM-2 lite)**:
  * Review intervals ladder: 1 → 3 → 7 → 14 → 30 days.
  * Items not seen in 3 consecutive sessions get an implicit "correct" credit.
  * Mastery requires 3 consecutive successful reviews.
  * Run **Practice My Mistakes** to clear daily cards via vocal quizzes. Success advances the error toward **Mastery**.
* **Error Tracker Window**: Open **★ My Mistakes** in the sidebar. View all tracked errors, their state (pending/mastered/stubborn), category tags, and schedule. Delete or reset items individually.

---

## 15. Mistake Genome — Your Personal Error Profile

The **Mistake Genome** is a learner-friendly rollup of your recurring errors, visible in the Dashboard.

* Each SRS error carries a category tag (Articles, Plurals, Verb Tense, Prepositions, Register, Konglish, etc.).
* The Mistake Genome aggregates these using a **frequency × lapse weight** formula, so categories that keep coming back despite reviews appear larger.
* The Dashboard displays the top 5 categories as a progress bar, giving you a clear visual of where your L1 interference is concentrated.
* Hover tooltips explain each category in plain English (e.g., *"Articles: missing 'the', 'a', 'an' before nouns"*).

---

## 16. Audio Pronunciation Analysis

When enabled in **Preferences → Analysis**, MedVoiceTrainer captures your mic audio during the session (up to ~3 minutes of PCM16 audio) and sends it to **Gemini 2.0 Flash** along with your transcript for L1-specific pronunciation coaching.

| L1 | Focus Areas |
| :--- | :--- |
| **Korean** | r/l confusion, f/p substitution, th→d/t, final-consonant vowel insertion, wrong syllable stress |
| **Mandarin Chinese** | final consonant dropping, l/n confusion, tone-based stress transfer, sh/s and zh/z |
| **Spanish** | epenthetic vowel before s+consonant, b/v conflation, vowel reduction |
| **Arabic** | emphatic vs. non-emphatic consonants, p/b substitution, short vowel reduction |
| **Hindi/Urdu** | retroflex consonants, dental/alveolar confusion, aspirated/unaspirated stops |
| **Tagalog** | schwa substitution, r-trill vs. flap, stress placement |

Pronunciation corrections feed directly into your SRS loop and appear in the Corrections tab of the Feedback Window.

> **Tip:** Requires headphones. If your speaker audio is captured by the microphone, the analysis will be inaccurate.

---

## 17. Attending Case Presentation Chaining

Chains history-taking skills directly to clinical presentation training (deferred or immediate):

1. Complete a clinical interview under **Patient Encounter**.
2. Go to **Session History** (or the History tab), select that session, and click **`📋 Present Case`**.
3. The app loads the patient details into a case presentation session, bringing the Encounter tab back to the front, where the AI Attending asks: *"Please present the patient from Room 4."*
4. Present the case using SBAR/SOAP formatting, and answer the attending's follow-up questions.

---

## 18. Anki Decks & Word Document Exports

* **Anki Decks (`.apkg`)**:
  * Automatically creates flashcards from your corrections. Export from the feedback window or bulk-export from the History tab.
* **Word Reports (`.docx`)**:
  * Generates structured reports containing scores, checklists, SOAP notes, and corrections. Can be set to auto-save in Preferences.

---

## 19. In-App Help Wiki

A fully integrated, searchable help viewer accessible via **Help → User Guide & Wiki**.

* **Multilingual**: Automatically loads the `USER_GUIDE_<LANG>.md` file matching the app's current UI language. A language dropdown in the toolbar lets you switch between available guides.
* **TOC Sidebar**: Parses all headings (H1/H2/H3) and builds a clickable Treeview table of contents for fast navigation.
* **Full-Text Search**: Type any keyword in the search bar and press Enter (or click **Find**). All matches are highlighted in the content panel; use **↑ Prev** / **↓ Next** to jump between results.
* **External Links**: Hyperlinks in the guide open in your default browser.
* Always re-openable: **Help → User Guide & Wiki** (keyboard shortcut or menu).

---

## 20. UI Language & Localization

MedVoiceTrainer's entire interface can be displayed in 8 languages:

| Language | Code | Status |
| :--- | :--- | :--- |
| English | en | ✅ Built-in fallback |
| Korean (한국어) | ko | ✅ Reviewed |
| Spanish (Español) | es | 🔄 In progress |
| Mandarin Chinese (中文) | zh | 🔄 In progress |
| Arabic (العربية) | ar | 🔄 In progress |
| Hindi/Urdu (हिन्दी) | hi | 🔄 In progress |
| Portuguese (Português) | pt | 🔄 In progress |
| Tagalog | tl | 🔄 In progress |

Switch the UI language via **Preferences → UI Language**. English fills any string not yet translated in in-progress locales. The language change takes effect on next launch (or after re-rendering).

---

## 21. API Cost Reports & Preferences Configuration

Configure options via **Preferences** to fit your hardware and budget:

* **Voice & Feedback**:
  - Change Voice Backend (Demo, Gemini Live, OpenAI Realtime).
  - Select post-session Feedback AI (Demo, Claude, Gemini, OpenAI).
  - Toggle **Echo Prevention** (mutes microphone while AI is speaking, preventing speaker feedback loop).
  - Modify **AI Speaking Pace** (Slow learner mode, Normal, Fast, Challenge: busy hospital) to train listening to fast-speaking attendings.
* **Audio Devices**:
  - Pick specific Input (Microphone) and Output (Speaker) hardware.
  - **Mic Level Indicator**: A real-time loudness bar. *Tip: If WASAPI drivers on some Windows laptops silently cut off audio capture, select the [MME] driver version of your microphone instead.*
  - **Speaker Test**: Plays a test beep tone to confirm output configuration.
* **API Keys**: Masked entry forms that persistently serialize keys to `.env`.
* **Export & Learning**:
  - Configure Docx directory, Auto-save docx toggle, and require typing SOAP notes.
  - Set **Native Language** (Korean, Chinese, Spanish, etc.) to load custom grammar models.
  - Set **UI Language** for the interface display language.
* **Analysis**:
  - Toggle post-session **Pronunciation Analysis** (transmits recording buffer to Gemini for L1 accent corrections).
  - Toggle TTS shadow playback engine (Windows, Gemini, OpenAI).
* **Privacy**:
  - Toggle **Anonymous Telemetry** (coarse usage counters only — no audio, no transcripts, no text ever leaves the device). A complete no-op if no telemetry endpoint is configured.

*All session costs are written immediately into `db/cost_reports/cost_report_*.txt` after analysis is completed.*

---

## 22. FAQ & Scoring Rubrics

**Q: No audio is being recorded / AI does not respond.**
* Check Windows Settings → Privacy & Security → Microphone access. Ensure the correct hardware is selected in Preferences. The app issues an alert if no input is captured for 12 seconds. If WASAPI drivers cause silent failures, switch to the [MME] driver version of your mic in Preferences.

**Q: How do I reset my progress / start fresh?**
* Delete or rename the `db/sessions.db` file. The app will create a fresh database on next launch. Your API keys (in `.env`) and custom scenarios (in `data/custom/`) are preserved.

**Q: The advanced practice modes (Exam, Teach-back, Interview, Lounge, Custom, …) are not visible in the sidebar.**
* Complete your first session and the tabs will unlock automatically. Alternatively, click **＋ Show all modes** at the bottom of the sidebar to unlock everything immediately.

**Q: My confidence check-in dialog appeared — what is it?**
* Every 5 completed sessions, a quick confidence check-in asks you to rate your improvement (1–3 stars). The rating is stored locally only. No text, transcript, or personal information is transmitted.

---

### Scoring Rubrics (0-10 Range)

* **9-10 (Attending / Expert)**: Flawless grammar, accurate terminology, systematic clinical reasoning, natural pace, and professional tone.
* **7-8 (Competent / Pass)**: Safe clinical choices, clear communication, minor grammatical issues.
* **5-6 (Developing)**: Structurally weak, minor diagnostic gaps, hesitations, requires listener effort.
* **1-4 (Critical / Fail)**: Diagnostic safety issues, severe language barriers, word-only inputs, or silent blocks.
