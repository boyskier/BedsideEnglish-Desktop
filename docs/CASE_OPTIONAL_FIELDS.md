# Case JSON — optional fields

The case files under `data/cases/**` share the desktop-era schema. Every field below is
**optional and backward-compatible**: a case that omits it behaves exactly as before, so existing
files and any non-Android consumer of the same JSON keep working unchanged (see the "Scenario JSON
compatibility" constraint in `CLAUDE.md`).

## Clinician-visible investigation results

These fields support spoken-English practice, **not a complete electronic medical record**. Author
only the few results that materially change what the learner needs to say in this case. Do not add
an entire CBC, chemistry panel, urinalysis, or imaging report just because it would exist in real
life. Usually 1-4 carefully chosen rows are enough; omit unrelated normal values.

All values must be authored and clinically reviewed in the case JSON. The runtime never asks an AI
to generate, complete, or reinterpret a missing result. Keep each result consistent with
`clinical_knowledge`, `reference_soap.objective`, and the intended diagnosis. Include a unit and
reference range when they make the spoken task clearer; qualitative ECG, imaging, microbiology, and
urinalysis results may use a plain-English `value` with an empty unit.

### `available_results` (array)

Results already available to the clinician **before** the encounter begins. When this array has at
least one valid row, Android opens a pre-encounter results table before starting the microphone and
keeps the same table reachable from the live encounter header.

```json
"available_results": [
  {
    "id": "serum_sodium_initial",
    "test": "Serum sodium",
    "value": "128",
    "unit": "mEq/L",
    "reference_range": "135-145",
    "flag": "low",
    "specimen": "Blood",
    "collected_at": "Before today's encounter",
    "note": "Optional short context"
  }
]
```

Required fields are `test` and `value`; `id` should be stable and unique within the case. Supported
display flags are `normal`, `low`, `high`, `abnormal`, `positive`, and `critical`. Unknown flags are
shown without special clinical semantics. `value`, `unit`, and `reference_range` are deliberately
strings so authored values such as `Negative`, `<0.014`, or a concise ECG finding remain exact.

Do not duplicate a result here merely because it appears in the reference SOAP. Add it only when
the learner is meant to see and discuss it from the beginning. The patient may say they were told a
test was abnormal, but the exact clinician-facing result belongs here rather than in patient speech.

### `investigation_events` (array)

Pre-authored result bundles that become available during an encounter after the learner explicitly
orders the corresponding investigation. Android watches each completed learner transcript locally;
when an order term appears near an order intention such as *order*, *obtain*, *check*, *run*,
*draw*, *perform*, or *repeat*, it immediately shows a non-blocking “result available” prompt. It
does not wait for the current patient audio turn to finish and does not use a model tool call.

```json
"investigation_events": [
  {
    "id": "initial_troponin",
    "title": "Initial high-sensitivity troponin T",
    "order_terms": ["troponin", "cardiac biomarkers", "cardiac enzymes"],
    "availability_message": "The initial high-sensitivity troponin T is now available.",
    "results": [
      {
        "id": "troponin_t_initial",
        "test": "High-sensitivity troponin T",
        "value": "0.45",
        "unit": "ng/mL",
        "reference_range": "<0.014",
        "flag": "critical",
        "specimen": "Blood",
        "collected_at": "Initial sample"
      }
    ]
  }
]
```

Each event requires a stable `id`, a learner-facing `title`, at least one distinctive
`order_terms` entry, and at least one valid result. One event may contain several tightly related
rows when they must arrive together, but prefer separate events when the learner could reasonably
order or receive them separately.

Authoring rules for reliable speech matching:

- Include common spoken names and abbreviations (`ECG`, `EKG`, `12-lead`), not every theoretical
  synonym.
- Use terms specific enough not to appear casually in ordinary history-taking. Avoid generic
  triggers such as `blood`, `test`, `labs`, `scan`, or `urine` by themselves.
- Do not write result values into `order_terms`.
- A bare mention or history question should not trigger an event; the runtime also requires nearby
  order intent. Nevertheless, author terms conservatively because STT wording is noisy.
- Never create a dynamic event whose value is unknown. Pending or genuinely future results should
  remain absent rather than be fabricated.

The first examples are `nephro/nephro_035.json` (`available_results`) and `em/em_001.json`
(`investigation_events`). The other Emergency Medicine cases intentionally contain no invented
results yet; add only case-relevant, reviewed values in later authoring passes.

### `care_setting` (string)

Controls the standard-patient setting without creating a separate Practice-tab category. Supported
values currently include `emergency_department`, `outpatient_clinic`, `urgent_care`, and
`hospital_ward`. Emergency Medicine's 45 cases remain in the existing Encounter filters and use
`emergency_department` plus the `emergency_encounter` evaluation template.

## `doorknob_disclosure` (string)

A concealed worry the standard patient blurts out *only* as the doctor is wrapping up — the classic
"hand on the doorknob" moment ("Oh… actually, doctor, before I go —"). Written from the patient's
point of view, second person, phrased as something they were reluctant or embarrassed to raise.

Only used in **encounter** mode (standard patient template). Delivered via the patient system
prompt (`PromptBuilder.buildSystemPrompt` → `DOORKNOB_ADDENDUM`), so it needs no runtime injection
and survives a mid-session reconnect.

```json
"doorknob_disclosure": "you have actually had a few of these same chest pains over the past two weeks, but they went away, so you told yourself it was nothing"
```

## `doorknob_probability` (number, 0.0–1.0, default 0.7)

How often the doorknob actually fires. `MainViewModel` rolls this **once per session** at start and
bakes the result into the immutable system prompt, so the doorknob happens on some runs of a case
and not others (a real doorknob moment isn't guaranteed), and a reconnect never re-rolls it. Ignored
when `doorknob_disclosure` is absent.

```json
"doorknob_probability": 0.8
```

## `sp_script` (object) — the standardized-patient script

The facts the patient gives when asked, the triage vitals, and the examination findings, authored
once in English and read by **every** track: the English standard patient (`prompt_builder._standard_patient_prompt`) and
the Korean CPX patient (`kmle_cpx.build_patient_prompt`). When a case has script rows, both patients
get those rows instead of `hpi_details`, a row topic starting with "Opening" is what the English
patient says first (in place of the clinician-worded `chief_complaint`), and rows that list several
absent facts or hold the patient's own idea/concern/expectation are tagged so each waits for its own
question (`sp_script.lists_absent_facts`, `sp_script.is_patient_perspective`; parsing in `app/analysis/sp_script.py`).
Without it the live model has only `hpi_details` and must improvise every pertinent negative
("Any fever?", "Does it smell?"), which is where patients drift from the diagnosis. With it, fixing
a case fixes it in every language.

```json
"sp_script": {
  "vitals": {"temp_c": 36.8, "hr": 72, "rr": 14, "bp": "118/76", "spo2": 99},
  "history": [
    {"topic": "Opening statement", "answer": "It burns every time I pee, and I keep needing to go."},
    {"topic": "Fever or chills", "answer": "No, no fever or chills at all."}
  ],
  "exam": [
    {"maneuver": "abdominal_palpation", "finding": "Mild suprapubic tenderness; bladder not palpable.", "response": "pain"},
    {"maneuver": "cva_tenderness", "finding": "No tenderness on either side.", "response": "none"}
  ]
}
```

- `vitals`: `temp_c` (one decimal), `hr`, `rr`, `spo2` (integers), `bp` (`"systolic/diastolic"`).
  Shown on the Korean CPX problem sheet; must agree with `reference_soap.objective`.
- `history`: 12–45 `{topic, answer}` rows. `answer` is what is said aloud when asked — first person,
  or the parent / family member for a child or a patient who cannot speak for themselves — in lay
  words. It covers the presenting complaint's pertinent positives and negatives, the case's
  `teaching.must_ask`, and the background (PMH, meds, allergies, smoking, alcohol, work, family,
  sexual / menstrual history where relevant). It must never contradict the case fields.
- `exam`: `{maneuver, finding, response}`. `maneuver` must be an id in `data/exam_maneuvers.json`
  (the Android build enforces this); `finding` is the objective observation (never spoken by the patient);
  `response` is `pain` or `none` and is the only thing the patient acts out. In the Korean CPX track
  a learner turn that performs the maneuver (matched locally against the vocabulary's trigger
  phrases, like investigation orders) reveals the finding as a study aid, and the result card lists
  every finding and whether it was examined.

English only, like the rest of the case (`validate_teaching.py` rejects Hangul). The library's
scripts are authored and validated in the Android repo (`tools/kmle/generate_sp_scripts.py`) and
copied here with `tools/sync_content.py`; do not hand-edit them on the desktop side.

## `clinical_knowledge` (object)

Optional, reviewable ground truth for post-encounter misconception feedback. When present,
`AnalysisPromptBuilder` tells the evaluator to prefer this block over prose in `reference_soap`.
When absent, the evaluator falls back conservatively to the case facts, `teaching`, learning
objectives, reference SOAP, and rubric. The fallback must omit an uncertain finding rather than
invent a citation, dose, exception, or patient fact.

```json
"clinical_knowledge": {
  "topic": "Acute coronary syndrome evaluation",
  "review_status": "guideline-grounded sample; clinician review still recommended before release",
  "reviewed_at": "2026-08-10",
  "core_concepts": ["Symptoms alone do not distinguish STEMI, NSTEMI, and unstable angina."],
  "diagnostic_clues": ["Ongoing substernal pain at rest with arm radiation"],
  "common_misconceptions": ["Calling the pain heartburn does not make reflux a safe diagnosis."],
  "dangerous_errors": ["Reassuring the patient before urgent ACS evaluation"],
  "management_principles": ["Escalate to an acute chest-pain pathway."],
  "boundaries_and_exceptions": ["Exact treatment depends on findings and contraindications."],
  "source_refs": [{"title": "Guideline title", "url": "https://example.org/guideline"}]
}
```

The first analysis call returns only misconceptions grounded in an exact learner quote. Missing
questions and unspoken knowledge stay in `checklist_results`; silence is never treated as proof of
an incorrect belief. A learner can request a deeper explanation after scoring. That optional
second call teaches the already-confirmed finding and does not rescore the encounter. Its result is
stored inside the session's existing `rawEvalJson`, so no database migration is required.

The three initial authored examples are `cardio/cardio_001.json`, `pulm/pulm_001.json`, and
`allergy/allergy_002.json`.

## `teaching` (object)

The **Open Book** answer sheet: the diagnosis behind the case, and the questions that diagnosis
obliges the learner to ask. Encounter mode only, and shown only when the learner opens it.

It exists for a preclinical learner whose English is fine but whose clinical knowledge is not. Told
"substernal chest pain radiating to the left arm" they cannot name the disease, so they have nothing
to ask, so an open microphone is a wall rather than a speaking exercise. Open Book hands the clinical
half back so the language half is the only load left.

```json
"teaching": {
  "diagnosis": "Chronic Stable Angina",
  "one_liner": "Fixed coronary narrowing: predictable chest tightness at a predictable level of effort.",
  "differentials": ["GERD", "Musculoskeletal chest pain", "Anaemia"],
  "red_flags": ["Pain at rest, or at lower effort than before"],
  "must_ask": [
    {
      "objective": "Relationship to exertion",
      "say": "Does it come on when you walk uphill, and settle when you rest?",
      "domains": ["aggravating", "relieving"],
      "keywords": ["walking", "stairs", "uphill", "exercise", "rest"]
    }
  ]
}
```

All learner-facing case content is English-only. Do not add language-specific companion fields;
`tools/teaching/validate_teaching.py` rejects the retired `diagnosis_native`, `one_liner_native`,
and `hint` fields as well as Korean text anywhere in a case JSON.

Every field is optional, including the block itself. `OpenBookEngine` degrades in steps rather than
all at once:

| Missing | Effect |
|---|---|
| the whole block | The diagnosis is parsed out of `reference_soap.assessment` instead (works for ~96% of the library), and `objective_cues` — if the case has any — serves as the checklist. |
| `differentials` | Level 1 (the candidate shortlist) is skipped; the first tap reveals the diagnosis. |
| `must_ask` | The sheet stops at level 2. The learner is told so rather than shown an empty checklist. |
| `say` on a row | That row can be read but not spoken; the case cannot reach level 4. |
| a nameable diagnosis anywhere | No card, and no entry point on screen. |

### `teaching.closing` (object)

The **closing script**: what to say once the questions run out and the patient asks "so what do I
do now, doctor?".

Levels 1–4 above cover only the first half of a consultation. The second half is separately graded
(`data/eval/history_taking.json` scores *differential verbalized to patient*, *management plan
communicated* and *used Teach-back method*) and was previously unscaffolded, which is exactly where
a learner who can take a history in English still runs aground.

It rides on **its own two-step ladder**, independent of the levels above — a learner who worked the
whole history out unaided should not have to tap through the diagnosis and the model questions to
reach the one thing they were stuck on, and the session should not then report itself to the
evaluator as maximally scaffolded. The two are recorded separately in `practice_aids`
(`sections_revealed` and `closing_revealed`).

```json
"teaching": {
  "closing": {
    "explain": [
      {"say": "Your heart muscle isn't getting enough blood when you push yourself.",
       "point": "Explain the narrowed artery in plain language"}
    ],
    "plan": [
      {"say": "I'd like to start you on a tablet and arrange a treadmill test.",
       "chart_note": "Aspirin + statin, refer for exercise tolerance testing"},
      {"say": "Does that sound alright to you?"}
    ],
    "safety_net": {"say": "If the pain comes on while you're resting, or lasts more than twenty minutes, call an ambulance."},
    "teach_back": {"say": "Just so I know I explained it clearly — how would you tell your wife what we found?"}
  }
}
```

Each of the four moves takes either one line object or an array of them. A line is
`{say, point, chart_note}`:

- **`say`** — the English sentence, in the register a doctor uses with a patient. A `___` in it is a
  deliberate blank for the learner to fill; pair it with a `point`.
- **`point`** — short English coaching note on what this line has to achieve. Shown at step 1 so the
  learner attempts their own wording before the model sentence appears at step 2.
- **`chart_note`** — the clinical wording this line came from, shown **labelled as something not to
  say aloud**. Never spoken by the TTS and never offered to the typing box.

**Omit the block and the engine derives one for every case.** The derivation is deliberately
conservative about clinical content: it fills `explain` from `diagnosis`/`one_liner`, `safety_net`
from `red_flags`, `teach_back` from a fixed sentence, and leaves the plan itself as a blank with the
case's `reference_soap.plan` beside it as the chart-wording contrast. Rewriting a chart plan
("Activate Massive Transfusion Protocol") into a sentence aimed at a patient would produce bad
English and, worse, a preclinical learner reciting management they do not understand — so the gap
between the two registers is presented as the lesson rather than papered over.

Authoring the block **replaces the derived script wholesale**, so an authored `closing` that omits
`safety_net` closes the visit without telling the patient when to come back.
`tools/teaching/validate_teaching.py` warns about that, and about a `say` that reads as chart
wording.

`must_ask` rows deliberately use the same `{objective, say}` core shape as `objective_cues`, so an
authored cue list feeds Open Book unchanged and `GuidedCueEngine` keeps working as before.

`domains` (keys from `data/history_domains.json`) and `keywords` compile into the same
`CoverageEngine` (Desktop: `app/analysis/coverage_engine.py`) rules
the live checklist uses, so the sheet's rows tick themselves off the transcript as the learner asks.
Any **one** domain or keyword satisfies a row. Keywords must be distinctive single words in ordinary
spelling — the engine stems once, and conversational filler ("back", "before", "worse") ticks rows
that were never asked. These ticks are a reading aid and are never graded.

Authoring guidance and the generator prompt for the rest of the library live in
`tools/teaching/GENERATE.md`; `tools/teaching/validate_teaching.py` checks shape, domain keys and
keyword quality.

Opening the sheet writes `practice_aids.open_book` / `practice_aids.sections_revealed` /
`practice_aids.closing_revealed` into the session's case snapshot, which `AnalysisPromptBuilder`
turns into an explicit instruction not to penalize the scaffolding. Scores are unaffected; the
feedback report names which aids were used.

---

Related runtime behavior (no case fields required):

- **Pre-visit briefing** (`practice_aids.briefed`, Preferences → *Brief me before each encounter*,
  default off). Shows the diagnosis and the `must_ask` checklist *before* the microphone opens,
  the way a ward handover does, and starts the sheet at level 3. It exists because the levels above
  are one axis — how much the learner gives up mid-encounter — and clinical knowledge is a different
  one. Briefed, a learner short on medicine carries one load into the room (say it in English)
  instead of two, which is the only load this app ever meant to train. The analysis prompt is told
  the session was never a diagnostic exercise, so the student is neither credited nor faulted for
  knowing what was wrong.
- **Microphone policy while the sheet is open** (`open_book_mic_policy`, default `reading`). Levels
  1–2 are read and thought about, so the mic mutes; levels 3–4 and the closing script are meant to
  be read aloud *to the patient*, so it comes back automatically. `always` restores the old
  exam-style behaviour and `never` leaves the mic alone. Any manual mute or unmute hands control
  back to the learner for the rest of the session.
- **Pinned strip.** Once the checklist or the closing is open, a one-line strip above the composer
  keeps the live tick count and the next uncovered objective visible with the sheet closed, so the
  learner is not choosing between reading the sheet and talking to the patient.

- **Natural closure.** The learner leads the visit to its end. Every standard patient is told never
  to signal they're ready to finish, never to leave on their own, to ask a question only when
  explicitly invited (one still-unexplained worry, otherwise "No, not right now"), and always to stay
  engaged if the doctor asks anything more — see `PromptBuilder`'s `CLOSURE_BEHAVIOR_ADDENDUM`. A case's
  `doorknob_disclosure` still fires at the closing moment, preserving the "one more thing, doctor"
  grab-back that a hard auto-close would break.
- **Wrap-up nudge.** A deterministic, local `WrapUpDetector` raises a soft "good time to wrap up"
  banner near the End button once the encounter is substantially complete. It only ever *suggests*;
  the learner always decides when to end.

