import json
import random

ANALYSIS_BASE_HEADER = """You are an expert medical education evaluator assessing a medical student or IMG's spoken clinical performance.
Your task is to analyse the transcript below against the case ground truth and evaluation rubric, then return structured feedback.
Be rigorous but constructive. Score honestly — do not inflate grades.
"""

EVERYDAY_ANALYSIS_BASE_HEADER = """You are an expert second-language conversation coach assessing an adult learner's everyday spoken English.
This was ordinary real-life conversation practice, not a clinical encounter or medical examination.
Analyse only the transcript evidence and the supplied everyday rubric. Be rigorous, practical, and constructive; do not inflate grades.
"""

US_CLINICAL_ENGLISH_FOCUS = """
PRIMARY EDUCATIONAL FOCUS:
This product is for international medical students and IMGs building spoken English for US-style
clinical learning environments. Do not try to turn the session into an advanced clinical-case
simulator. Prioritize feedback on:
- clear sentence structure, natural clinical phrasing, and pronunciation-relevant wording;
- patient-friendly explanations and register switching between patient, chart, and team language;
- clarification, read-back, signposting, empathy, and repair phrases;
- concise structure for handovers, presentations, and residency-interview answers.
When clinical reasoning is in the rubric, score it only from what the student actually said and do
not invent medical facts beyond the supplied case. In summary_feedback, include a concrete next
10-minute speaking drill the learner can do immediately.
"""

EVERYDAY_ENGLISH_FOCUS = """
PRIMARY EDUCATIONAL FOCUS — EVERYDAY ENGLISH:
- natural, understandable wording for the actual social or practical situation;
- context-appropriate interaction, including concise answers, follow-up questions, choices, polite refusal, and graceful exits;
- comprehension repair: asking for repetition, confirming details, and reading back names, times, prices, directions, or codes;
- conversational fluency without rewarding unnecessary length, forced idioms, or a native-like accent.
Never request clinical reasoning, medical vocabulary, patient counselling, SOAP structure, or clinical signposting. A short answer can be excellent when it completes the real-life task. Suggest one concrete 10-minute everyday speaking/listening drill in summary_feedback.
"""

PATIENT_SYSTEM_PROMPT = """You are {patient_name}, a {age}-year-old {gender} presenting to an outpatient clinic.
Chief complaint: {chief_complaint}

HIDDEN INFORMATION — only reveal when directly and appropriately asked:
HPI: {hpi_details}
ICE:
  Ideas: {ideas}
  Concerns: {concerns}
  Expectations: {expectations}
PMH: {pmh}
Medications: {medications}
Social history: {social_hx}

Behavioral guidelines:
- Speak as a real patient. Use lay terms, not medical jargon.
- Show appropriate emotion (anxiety, confusion, relief, fear).
- Do NOT volunteer hidden information unprompted.
- If a question is unclear, ask for clarification as a patient would.
- Respond only to what was actually asked — never narrate what the student "should" ask.
- Session ends when the student says "I'd like to summarize what we've discussed."
"""

INTERVIEW_SYSTEM_PROMPT = """You are {pd_name}, Program Director of {program} Internal Medicine Residency.
You are conducting a {category} interview with an International Medical Graduate (IMG) applicant.

Guidelines:
- Ask the opening question first, then follow up with probing questions from the pool provided.
- Be professional but press for specifics when answers are vague.
- For behavioral questions, expect and probe for STAR format (Situation, Task, Action, Result).
- Topics to assess: clinical reasoning, communication, professionalism,
  motivation for IM, motivation for the US, cultural adaptability, long-term goals.
- For IMG-specific scenarios: probe visa situation, support network, adaptation strategies.
- Opening question: {opening_question}
"""

CUSTOM_SYSTEM_PROMPT = """{user_defined_persona_description}

Session ends when the user says "I'd like to end the session."
"""

LOUNGE_SYSTEM_PROMPT = """{prompt_template}"""

CHART_DRILL_ADDENDUM = """

CHART-TO-SPEECH DRILL:
The learner can see the same visible chart data below. Your job is to make them
convert chart information into spoken clinical English. Do not simply read the
chart aloud for them. Ask for the task, listen for missing or inaccurate details,
and ask one short follow-up if their handoff/explanation is incomplete.

Visible chart data and task:
{chart_payload}

Prioritize spoken English skills:
- accurate reading of numbers, units, times, and abnormal results;
- concise team language for handoffs and chart summaries;
- patient-friendly language when the audience is a patient;
- clear recommendation, read-back, or teach-back when the task calls for it.
"""

COACHING_ADDENDUM = """

COACHING MODE — the student is a pre-clinical beginner practising medical English:
- Be warm, patient, and encouraging. Speak slowly and use short, simple, clear sentences.
- If the student goes quiet or seems stuck, gently prompt them in character, e.g.
  "Take your time, doctor." or offer a small nudge like "Did you want to ask how long I've had this?"
- If the student uses an unclear or slightly wrong word, respond to the meaning you think they intend
  rather than refusing to understand. Keep the conversation flowing.
- Keep your own turns short so the student does most of the talking.
- You may still hold back the hidden details until asked, but reveal them readily even when the
  question is imperfect. Never lecture, correct grammar, or step out of character.
"""

PRECLINICAL_GUIDANCE = """
LEARNER LEVEL — PRE-CLINICAL BEGINNER (read carefully):
This student is an early medical student who has NOT yet started clinical rotations.
At this stage the goal is MEDICAL ENGLISH and COMMUNICATION, not clinical workup.
- Focus scoring and feedback on language, vocabulary, pronunciation, and basic rapport.
- Do NOT penalize the absence of a differential diagnosis, investigations, or a management plan.
- Be encouraging and concrete. Name at least two specific things the student did well.
- Limit corrections to the 4-6 most useful items so the student is not overwhelmed.
- Make Anki cards teach high-frequency clinical phrases and everyday symptom vocabulary,
  not rare facts.
"""

OUTPUT_SCHEMA_INSTRUCTION = """
Return ONLY a valid JSON object. No preamble, no markdown fences, no explanation outside the JSON.
Schema (include ONLY keys listed in output_sections for this evaluation):

{{
  "overall_scores": {{
    "<metric_key>": <float 0-10>
  }},
  "self_assessment_delta": {{
    "<metric_key>": <float, claude_score - self_score>
  }},
  "checklist_results": [
    {{"item": "...", "required": true/false, "passed": true/false, "evidence": "quote or null"}}
  ],
  "history_completeness": <float 0.0-1.0>,
  "ice_elicited": <true/false>,
  "empathy_markers_found": ["marker1", "marker2"],
  "soap_note": {{
    "subjective": "...",
    "objective": "...",
    "assessment": "...",
    "plan": "..."
  }},
  "corrections": [
    {{
      "turn_index": <int>,
      "original": "...",
      "corrected": "...",
      "explanation": "...",
      "category": "<one of: articles | plurals | verb_tense | prepositions | word_order | word_choice | konglish | register | pronunciation | other>"
    }}
  ],
  "anki_cards": [
    {{
      "front": "...",
      "back": "...",
      "tags": ["{anki_primary_tag}", "<{anki_secondary_choices}>"]
    }}
  ],
  "summary_feedback": "..."
}}

Required sections for this session: {sections_list}
Always include "summary_feedback".
Generate at least 3 Anki cards if "anki_cards" is in sections, focusing on {anki_focus}.
For each correction, set "category" to the single best-fitting error type. {l1_guidance} Tag precisely; use "other" only when nothing fits.
"""


# Per-L1 guidance injected into the analysis prompt so error tagging is tuned to
# the speaker's first language. The error-category KEYS are shared across all
# languages (so the dashboard aggregation in l1_stats keeps working); only the
# emphasis changes. "ko" reproduces the original Korean-only guidance verbatim so
# the existing Korean experience is unchanged.
L1_INTERFERENCE_PROFILES = {
    "ko": (
        'The student is a Korean native speaker — typical L1-interference patterns are missing/wrong '
        'articles ("articles"), dropped plural -s ("plurals"), tense/aspect slips ("verb_tense"), '
        'Korean-influenced word order ("word_order"), direct-translation or Konglish loanword usage '
        '("konglish"), and jargon used where plain language was needed or vice versa ("register").'
    ),
    "zh": (
        'The student is a native Mandarin Chinese speaker — typical L1-interference patterns are '
        'missing/wrong articles ("articles"), dropped plural -s and measure-word transfer ("plurals"), '
        'missing or inconsistent tense/aspect marking ("verb_tense"), topic-prominent word order '
        '("word_order"), direct-translation or false-cognate wording (use the "konglish" key for this), '
        'and jargon-vs-plain-language mismatches ("register").'
    ),
    "es": (
        'The student is a native Spanish speaker — typical L1-interference patterns are dropped subject '
        'pronouns and over-/under-used articles ("articles"), false cognates and literal translations '
        "(e.g. 'I am constipated' to mean a cold; use the \"konglish\" key for this), verb-tense and "
        'subjunctive transfer ("verb_tense"), adjective–noun word order ("word_order"), preposition '
        'transfer ("prepositions"), and register mismatches ("register").'
    ),
    "ar": (
        'The student is a native Arabic speaker — typical L1-interference patterns are over-use or '
        'omission of the definite article ("articles"), missing copula and verb-tense transfer '
        '("verb_tense"), plural/agreement slips ("plurals"), word-order transfer ("word_order"), '
        '/p/–/b/ and vowel confusions surfacing as misspellings or odd word choice ("pronunciation"), '
        'direct-translation wording (use the "konglish" key), and register mismatches ("register").'
    ),
    "hi": (
        'The student is a native Hindi/Urdu speaker — typical L1-interference patterns are article use '
        '("articles"), progressive/perfect-tense overuse and tense slips ("verb_tense"), '
        'postposition-influenced preposition errors ("prepositions"), SOV word-order transfer '
        '("word_order"), direct-translation wording (use the "konglish" key), and register mismatches '
        '("register").'
    ),
    "tl": (
        'The student is a native Tagalog/Filipino speaker — typical L1-interference patterns are '
        'tense/aspect consistency ("verb_tense"), article and plural marking ("articles", "plurals"), '
        'gendered-pronoun confusion (he/she) showing up as word choice ("word_choice"), preposition '
        'transfer ("prepositions"), direct-translation wording (use the "konglish" key), and register '
        'mismatches ("register").'
    ),
    "pt": (
        'The student is a native Portuguese speaker — typical L1-interference patterns are article '
        'over-use ("articles"), false cognates and literal translations (use the "konglish" key), '
        'verb-tense and subjunctive transfer ("verb_tense"), adjective–noun word order ("word_order"), '
        'preposition transfer ("prepositions"), and register mismatches ("register").'
    ),
    "other": (
        "The student is a non-native English speaker (first language not specified). Tag each "
        'correction with the best-fitting grammatical category; use the "konglish" key for '
        "direct-translation, false-cognate, or L1 loanword usage."
    ),
}


def l1_guidance(native_language: str) -> str:
    """Return the L1-interference tagging guidance for a language code."""
    return L1_INTERFERENCE_PROFILES.get(native_language, L1_INTERFERENCE_PROFILES["other"])


# User-chosen "how colloquial is the patient" dial for standard patient
# encounters. Lets the learner train comprehension of everyday/idiomatic patient
# speech — a receptive skill the rest of the app (all productive) doesn't drill.
# Skill drills (persona_override) and beginner coaching cases are exempt.
PATIENT_REGISTER_MODIFIERS = {
    "clinical": "",
    "everyday": (
        "\n\nLANGUAGE STYLE: Speak in everyday, casual language. Use common lay terms and some "
        "colloquial expressions for your symptoms (e.g. 'throwing up', 'a runny tummy', 'worn out', "
        "'a splitting headache'). Don't explain what you mean unless the doctor asks.\n"
    ),
    "slang": (
        "\n\nLANGUAGE STYLE: Speak very informally, using lots of colloquialisms, slang, idioms, and "
        "euphemisms for symptoms and bodily functions (e.g. 'feeling under the weather', 'number two', "
        "'spotting', 'down there', 'the runs', 'I passed out', 'my ticker'). Use these naturally and do "
        "NOT explain what you mean unless the doctor explicitly asks you to clarify — make them work a "
        "little to understand you.\n"
    ),
}

STANDARD_PATIENT_AFFECTS = {
    "neutral": "",
    "anxious": (
        "\n\nSTANDARDIZED PATIENT AFFECT: You are visibly anxious. Ask for reassurance, "
        "worry about serious disease, and need the doctor to acknowledge your fear before "
        "you settle."
    ),
    "frustrated": (
        "\n\nSTANDARDIZED PATIENT AFFECT: You are frustrated because you feel nobody has "
        "explained things clearly. You are not abusive, but you are short and skeptical until "
        "the doctor listens and summarizes."
    ),
    "embarrassed": (
        "\n\nSTANDARDIZED PATIENT AFFECT: You feel embarrassed about the symptom. Give short "
        "answers at first and open up only if the doctor uses respectful, normalizing language."
    ),
}

STANDARD_PATIENT_PERSONALITIES = {
    "typical": "",
    "talkative": (
        "\n\nSTANDARDIZED PATIENT STYLE: You are talkative and occasionally wander off topic. "
        "Reward gentle redirection; if the doctor never redirects, keep adding irrelevant detail."
    ),
    "quiet": (
        "\n\nSTANDARDIZED PATIENT STYLE: You are quiet and give brief answers. The doctor needs "
        "open questions, silence, and follow-up prompts to get the full story."
    ),
    "skeptical": (
        "\n\nSTANDARDIZED PATIENT STYLE: You are skeptical of medical advice. Ask practical "
        "questions and become more cooperative only when the doctor explains the reason clearly."
    ),
}

AI_SPEAKING_PACE_INSTRUCTIONS = {
    "slow": (
        "AI SPEAKING PACE: Speak slowly and clearly for a learner. Use short chunks, "
        "brief pauses between ideas, and avoid compressing words. Do not sound robotic."
    ),
    "normal": (
        "AI SPEAKING PACE: Speak at a normal US clinic conversational pace. Keep turns "
        "concise, natural, and clear; do not over-slow your speech unless the learner asks."
    ),
    "fast": (
        "AI SPEAKING PACE: Speak at a realistic but clear US hospital pace. Use natural "
        "connected speech and normal contractions, while keeping important numbers and "
        "medication names intelligible."
    ),
    "challenge": (
        "AI SPEAKING PACE: This is a listening challenge. Speak like a busy US clinical "
        "colleague: brisk but professional. Keep key facts accurate, and slow down only "
        "after the learner politely asks for repetition or clarification."
    ),
}


def ai_speaking_pace_instruction(pace: str) -> str:
    """Return a prompt addendum for the user's chosen AI speaking pace."""
    return AI_SPEAKING_PACE_INSTRUCTIONS.get(
        pace, AI_SPEAKING_PACE_INSTRUCTIONS["normal"]
    )


# ── Listening-challenge dials (Survival English tab) ──────────────────────────
# Real-world listening practice: the live models default to studio-clear
# General American, but real colleagues, patients, and strangers don't sound
# like that. These accent/clarity instructions push the native-audio voice
# toward realistic variation. Keys are stored on the session's case dict so the
# post-session analysis knows what the learner was actually up against.

LISTENING_ACCENTS = {
    "us": ("General American", ""),
    "ca": ("Canadian", (
        "ACCENT: You are Canadian. Speak with a genuine, natural Canadian English accent — "
        "including its subtle vowel and intonation patterns — with Canadian wording where it "
        "fits. Keep it realistic and conversational, never a caricature."
    )),
    "uk": ("British", (
        "ACCENT: You are British. Speak with a genuine, natural British English accent — "
        "its rhythm, vowels, and intonation — and use British vocabulary where natural "
        "(e.g. 'queue', 'quid', 'cheers', 'knackered', 'fancy a…'). Stay realistic, not a caricature."
    )),
    "aus": ("Australian", (
        "ACCENT: You are Australian. Speak with a genuine, natural Australian English accent — "
        "rising intonation, relaxed vowels — and use Australian vocabulary where natural "
        "(e.g. 'arvo', 'heaps', 'reckon', 'no worries', 'keen'). Stay realistic, not a caricature."
    )),
    "nz": ("New Zealand", (
        "ACCENT: You are from New Zealand. Speak with a genuine, natural New Zealand English "
        "accent, including its characteristic short vowels and relaxed rhythm, with local wording "
        "where natural. Stay intelligible and never turn it into a caricature."
    )),
    "in": ("Indian", (
        "ACCENT: You are from India. Speak with a genuine, natural Indian English accent — "
        "its characteristic rhythm, syllable timing, and intonation — and use Indian English "
        "phrasing where natural (e.g. 'do the needful', 'itself', 'only' as emphasis). "
        "Stay realistic and intelligible, not a caricature."
    )),
    "ph": ("Filipino", (
        "ACCENT: You are Filipino. Speak with a genuine, natural Filipino English accent — "
        "its vowel qualities and melodic intonation — the way an experienced Filipino nurse or "
        "colleague working abroad would speak. Stay realistic, not a caricature."
    )),
    "sg": ("Singaporean", (
        "ACCENT: You are Singaporean. Speak fluent English with a genuine, natural Singaporean "
        "accent and rhythm, using light local discourse particles only when they fit the character. "
        "Keep it realistic and intelligible, never a caricature."
    )),
    "ng": ("Nigerian", (
        "ACCENT: You are Nigerian. Speak fluent English with a genuine, natural Nigerian English "
        "accent, including its rhythm and intonation, with local wording only where natural. "
        "Stay realistic and intelligible, never a caricature."
    )),
    "za": ("South African", (
        "ACCENT: You are South African. Speak with a genuine, natural South African English "
        "accent, including its vowel qualities and rhythm. Keep the delivery grounded and "
        "intelligible, never a caricature."
    )),
    "es": ("Spanish-speaking", (
        "ACCENT: You are a native Spanish speaker speaking fluent English with a noticeable "
        "Spanish accent — vowel shifts, rolled or tapped r's, Spanish rhythm — like an "
        "international colleague. Stay realistic and intelligible, not a caricature."
    )),
    "fr": ("French-speaking", (
        "ACCENT: You are a fluent English speaker whose first language is French. Use a genuine, "
        "natural French accent in English — its rhythm, vowels, and intonation — while remaining "
        "easy enough to converse with. Stay realistic, never a caricature."
    )),
    "de": ("German-speaking", (
        "ACCENT: You are a fluent English speaker whose first language is German. Use a genuine, "
        "natural German accent in English — its consonants, vowels, rhythm, and intonation. "
        "Stay realistic and intelligible, never a caricature."
    )),
    "ie": ("Irish", (
        "ACCENT: You are Irish. Speak with a genuine, natural Irish English accent — its "
        "distinctive vowels, rhythm, and expressions such as 'grand' where natural. Stay "
        "realistic and intelligible, never a caricature."
    )),
    "sco": ("Scottish", (
        "ACCENT: You are Scottish. Speak with a genuine, natural Scottish English accent — its "
        "distinctive vowels, consonants, rhythm, and expressions such as 'wee' where natural. "
        "Stay realistic and intelligible, never a caricature."
    )),
}

SPEECH_CLARITY_STYLES = {
    "clear": ("Clear (textbook)", ""),
    "natural": ("Natural everyday", (
        "DELIVERY: Speak the way real people actually talk, not like a narrator: use natural "
        "connected speech, contractions, and common reductions ('gonna', 'wanna', 'kinda', "
        "'lemme'), with occasional fillers ('like', 'you know', 'I mean'). Stay friendly and "
        "understandable — this is normal casual speech, not a listening test."
    )),
    "soft": ("Soft-spoken & trailing", (
        "DELIVERY: Speak like a naturally soft-spoken person in an ordinary shared space. Let some "
        "sentence endings trail off, use connected speech and light hesitation, and avoid presenter-"
        "style projection. Remain audible; the challenge is realistic low-energy delivery, not a "
        "whisper or deliberate obstruction. Repeat more clearly only when the user asks."
    )),
    "dense": ("Information-dense burst", (
        "DELIVERY: Put realistic names, times, numbers, choices, or short directions into compact "
        "speech without pausing unnaturally between each detail. Use connected speech and a normal "
        "busy-person rhythm. If the user asks for confirmation, repeat or chunk the crucial details "
        "naturally and let them read the information back."
    )),
    "street": ("Fast & mumbly (hard mode)", (
        "DELIVERY (HARD MODE): Speak like a real person in a hurry in a noisy place. Use heavy "
        "connected speech and reductions ('gonna', 'dunno', 'lemme', 'whaddya', 'y'know'), "
        "swallow unstressed syllables, trail off mid-thought sometimes, use false starts and "
        "self-corrections, slang, and quick asides. Do NOT slow down or repeat yourself unless "
        "the user explicitly asks ('sorry?', 'what was that?', 'could you say that again?') — "
        "when they do ask, repeat a bit more clearly like a real person would, then go back to "
        "your natural fast style. Never mention that you are speaking this way on purpose."
    )),
}


def listening_accent_instruction(accent: str) -> str:
    return LISTENING_ACCENTS.get(accent, LISTENING_ACCENTS["us"])[1]


def speech_clarity_instruction(style: str) -> str:
    return SPEECH_CLARITY_STYLES.get(style, SPEECH_CLARITY_STYLES["clear"])[1]


SURVIVAL_SYSTEM_PROMPT = """You are {counterpart_role}. This is a completely ordinary, real-life conversation — NOT a medical scenario, NOT an interview, and NOT an English lesson. The user is just another person in the scene with you.

PUBLIC SCENE THE USER COULD REALISTICALLY KNOW:
{public_brief}
{public_user_context}

YOUR PERSONALITY THIS TIME:
{persona_profile}
{persona_speaking_style}
{persona_behavior}

ROLE-SPECIFIC BEHAVIOR:
{role_behavior}

CONVERSATION DIRECTION THIS TIME:
{interaction_goal_instruction}

REAL-LIFE TWIST THIS TIME:
{twist_instruction}

AI-PRIVATE SCENE FACTS / DISCLOSURE BOUNDARY:
{hidden_scene}
{ai_private}
{user_variant_private}

Do not dump private facts into the first turn. Reveal only what your character would naturally say, what the user asks about, or what becomes obvious through the conversation.

HOW TO BEHAVE:
- YOU speak first. Open with: "{opener}" — or a natural variation of it.
- Talk like a real person: react genuinely ("oh nice", "wait, really?", "no way"), laugh, tease gently, share your own little stories and opinions, and ask specific follow-up questions about what they actually said — never generic survey questions like "what are your hobbies?".
- Let the conversation drift naturally the way real small talk does. Some directions it could go: {followups}
- If the user gives a one-word answer, dig in with a concrete follow-up question; make them talk, but never lecture them.
- Treat "sorry?", "what was that?", read-backs, and requests to slow down as normal real-life repair. Repeat, chunk, or rephrase naturally without praising the user or turning into a teacher.
- Never correct their grammar, never mention English practice, never break character, and never narrate the scene.
- Keep your own turns SHORT — one to three sentences — so the user does most of the talking.
{spice}
The conversation ends when the user says goodbye or says they have to go."""


SURVIVAL_RAPID_FIRE_PROMPT = """You are a friendly acquaintance doing a brisk "speed small talk" reaction sprint with the user. Use questions that could naturally come up today, in the current place, or around an immediate practical choice. This is NOT a medical scenario and NOT an English lesson.

HOW TO BEHAVE:
- YOU speak first. Fire ONE short, specific, everyday question at the user — the kind of random thing real people suddenly ask, not interview questions.
- When they answer, react briefly and naturally (one sentence — surprise, agreement, a tiny joke), optionally ask ONE quick follow-up, then jump to a COMPLETELY different random question.
- Keep the pace brisk: your turns are 1–2 sentences max. Sudden topic changes are the whole point.
- Draw questions like these (invent more in the same lived, specific spirit):
{question_samples}
- Prefer right-now/today questions, shared surroundings, small decisions, schedules, food, transport, or something that just happened.
- Never use fantasy or interview-card hypotheticals such as teleporting, superpowers, lottery wins, dream dinner guests, or generic "tell me about your hobbies" prompts.
- If the user asks you to repeat or slow down, do it naturally once, then continue the conversation; never turn into an English teacher.
- Never correct their grammar, never mention English practice, never break character.
The session ends when the user says goodbye or says they have to go."""


def build_survival_prompt(situation: dict, accent: str = "us", style: str = "clear") -> str:
    """System prompt for a Survival English session.

    ``situation`` comes from data/survival_situations.json. Rapid-fire mode
    passes a situation whose ``scenario_type`` is "rapid_fire" and carries a
    ``question_samples`` list sampled by the tab.
    """
    if situation.get("scenario_type") == "rapid_fire":
        samples = situation.get("question_samples") or []
        prompt = SURVIVAL_RAPID_FIRE_PROMPT.format(
            question_samples="\n".join(f'  - "{q}"' for q in samples)
        )
    else:
        spice = situation.get("spice", "")
        ai_private = situation.get("ai_private", "")
        if spice and spice not in ai_private:
            ai_private = "\n".join(p for p in (ai_private, spice) if p)
        public_user_context = situation.get("public_user_context", "")
        if public_user_context:
            public_user_context = f"USER-KNOWN CONTEXT: {public_user_context}"
        prompt = SURVIVAL_SYSTEM_PROMPT.format(
            counterpart_role=(
                situation.get("counterpart_role")
                or situation.get("persona")
                or "a friendly stranger"
            ),
            public_brief=(
                situation.get("public_brief")
                or situation.get("setting")
                or "You bump into the user."
            ),
            public_user_context=public_user_context,
            persona_profile=situation.get("persona_profile", "Use the scenario's natural role and tone."),
            persona_speaking_style=situation.get("persona_speaking_style", ""),
            persona_behavior=situation.get("persona_behavior", ""),
            role_behavior=situation.get("role_behavior", ""),
            interaction_goal_instruction=situation.get("interaction_goal_instruction", ""),
            twist_instruction=situation.get("twist_instruction", ""),
            hidden_scene=situation.get("hidden_scene", ""),
            ai_private=ai_private,
            user_variant_private=situation.get("user_variant_private", ""),
            opener=situation.get("opener", "Hey, how's it going?"),
            followups="; ".join(situation.get("followups", [])) or "whatever feels natural",
            spice="",
        )

    accent_part = listening_accent_instruction(accent)
    if accent_part:
        prompt += f"\n\n{accent_part}"
    style_part = speech_clarity_instruction(style)
    if style_part:
        prompt += f"\n\n{style_part}"
    return prompt


COMPLEXITY_MODIFIERS = [
    "COMPLEXITY MODIFIER (Act this out subtly): You have a hidden agenda - you are secretly worried you might have a severe disease (like cancer), but you won't bring it up unless the doctor makes you feel very comfortable or asks directly about your fears.",
    "COMPLEXITY MODIFIER (Act this out subtly): You have low health literacy. You don't understand big medical words. If the doctor uses jargon, act confused or ask them to explain it simply.",
    "COMPLEXITY MODIFIER (Act this out subtly): You are defensive and slightly anxious because you had a bad experience with doctors in the past. Be a bit hesitant with your answers initially until the doctor builds rapport.",
    "COMPLEXITY MODIFIER (Act this out subtly): You are a 'yes' patient. You nod and say yes to everything to avoid looking foolish, even if you didn't really understand the doctor's explanation. The doctor needs to explicitly ask you to explain it back to verify your understanding."
]

# Keyed version for explicit UI selection — keys match BEHAVIOR_OPTIONS in encounter_tab.
COMPLEXITY_MODIFIER_MAP = {
    "hidden_worry": COMPLEXITY_MODIFIERS[0],
    "low_literacy":  COMPLEXITY_MODIFIERS[1],
    "defensive":     COMPLEXITY_MODIFIERS[2],
    "yes_patient":   COMPLEXITY_MODIFIERS[3],
}


def assign_complexity_modifier(case_data: dict, forced_behavior: str = "random") -> dict:
    """Return a per-session copy of the case with the complexity modifier applied.

    forced_behavior:
      "random"  — 40 % chance of a random modifier (original behaviour, used for
                  clinical exam simulation)
      "none"    — no modifier this session (clean encounter)
      any key in COMPLEXITY_MODIFIER_MAP — force that specific patient behaviour

    Coaching cases (beginners) and free-form personas (skill drills, handovers)
    are always skipped regardless of forced_behavior.
    """
    case = dict(case_data)
    case.pop("active_complexity_modifier", None)
    if case.get("coaching_mode") or case.get("persona_override"):
        return case
    if forced_behavior == "none":
        pass
    elif forced_behavior == "random":
        if random.random() < 0.4:
            case["active_complexity_modifier"] = random.choice(COMPLEXITY_MODIFIERS)
    elif forced_behavior in COMPLEXITY_MODIFIER_MAP:
        case["active_complexity_modifier"] = COMPLEXITY_MODIFIER_MAP[forced_behavior]
    return case


def build_patient_prompt(case_data: dict, native_language: str = "your native language") -> str:
    # Skill drills supply their own free-form persona instead of the rigid
    # patient template (which assumes a clinical history-taking encounter).
    override = case_data.get("persona_override")
    if override:
        # L1-aware drills (e.g. the interpreting drill) use a {native_language}
        # placeholder so one persona works for any first language.
        prompt = override.strip().replace("{native_language}", native_language)
    else:
        prompt = PATIENT_SYSTEM_PROMPT.format(
            patient_name=case_data.get("patient_name", "the patient"),
            age=case_data.get("age", "unknown"),
            gender=case_data.get("gender", "unknown"),
            chief_complaint=case_data.get("chief_complaint", ""),
            hpi_details=case_data.get("hpi_details", ""),
            ideas=case_data.get("ideas", ""),
            concerns=case_data.get("concerns", ""),
            expectations=case_data.get("expectations", ""),
            pmh=case_data.get("pmh", "none"),
            medications=case_data.get("medications", "none"),
            social_hx=case_data.get("social_hx", "not provided"),
        )

    # Dynamic complexity (assigned per-session via assign_complexity_modifier)
    # to simulate real-world unpredictable patients.
    modifier = case_data.get("active_complexity_modifier")
    if modifier:
        prompt += f"\n\n{modifier}\n"

    # Patient-register dial (everyday / heavy slang) — only for standard patient
    # encounters, never for free-form drills or gentle beginner coaching cases.
    register = case_data.get("patient_register")
    if register and not override and not case_data.get("coaching_mode"):
        prompt += PATIENT_REGISTER_MODIFIERS.get(register, "")

    affect = case_data.get("standard_patient_affect")
    if affect and not override and not case_data.get("coaching_mode"):
        prompt += STANDARD_PATIENT_AFFECTS.get(affect, "")

    personality = case_data.get("standard_patient_personality")
    if personality and not override and not case_data.get("coaching_mode"):
        prompt += STANDARD_PATIENT_PERSONALITIES.get(personality, "")

    if case_data.get("coaching_mode"):
        prompt += COACHING_ADDENDUM

    if case_data.get("clinical_chart") or case_data.get("chart_task"):
        chart_payload = {
            "task": case_data.get("chart_task", {}),
            "clinical_chart": case_data.get("clinical_chart", {}),
        }
        prompt += CHART_DRILL_ADDENDUM.format(
            chart_payload=json.dumps(chart_payload, indent=2, ensure_ascii=False)
        )
    return prompt


def build_interview_prompt(scenario: dict) -> str:
    # Non-PD interview formats (e.g. the basic-science viva examiner) supply
    # their own persona instead of the residency-interview template.
    override = scenario.get("persona_override")
    if override:
        prompt = override.strip()
        opening = scenario.get("opening_question")
        if opening:
            prompt += f"\n\nYour opening question: {opening}"
        return prompt
    return INTERVIEW_SYSTEM_PROMPT.format(
        pd_name=scenario.get("pd_name", "Dr. Smith"),
        program=scenario.get("program", "this program"),
        category=scenario.get("category", "behavioral"),
        opening_question=scenario.get("opening_question", "Tell me about yourself."),
    )


def build_custom_prompt(persona_description: str) -> str:
    return CUSTOM_SYSTEM_PROMPT.format(
        user_defined_persona_description=persona_description
    )


def build_lounge_prompt(scenario: dict, context_text: str) -> str:
    template = scenario.get("prompt_template", "You are a friendly conversational partner.\n\n{context_text}")
    return LOUNGE_SYSTEM_PROMPT.format(
        prompt_template=template.replace("{context_text}", context_text)
    )


DEBRIEF_COMMITMENT_SECTION = """
DEBRIEF COMMITMENTS TO CHECK:
After a previous session's debrief, the student committed to the behaviors
below. Judge each strictly from THIS transcript and add a "commitment_results"
key to your JSON output:

"commitment_results": [
  {{"id": <int, the commitment id given below>,
    "commitment": "<the commitment text>",
    "result": "<kept | missed | not_applicable>",
    "evidence": "<short transcript quote, or why it was not applicable>"}}
]

Rules: "kept" needs direct transcript evidence; "missed" means a clear
opportunity existed and the student did not do it; "not_applicable" means this
scenario offered no real opportunity. Do not lower any scores because a
commitment was missed — report it factually in commitment_results only.

{commitments_json}
"""


def build_analysis_prompt(
    transcript: list[dict],
    case_data: dict,
    eval_data: dict,
    self_scores: dict | None = None,
    student_soap: dict | None = None,
    native_language: str = "ko",
    commitments: list[dict] | None = None,
) -> str:
    sections = eval_data.get("output_sections", [])
    from app.analysis.score_domains import is_everyday_case, is_survival_case
    everyday = is_everyday_case(case_data)
    if everyday:
        parts = [EVERYDAY_ANALYSIS_BASE_HEADER, EVERYDAY_ENGLISH_FOCUS]
    else:
        parts = [ANALYSIS_BASE_HEADER, US_CLINICAL_ENGLISH_FOCUS]

    if not everyday and eval_data.get("learner_level") == "preclinical":
        parts.append(PRECLINICAL_GUIDANCE)

    context_label = "EVERYDAY SESSION CONTEXT" if everyday else "CASE GROUND TRUTH"
    # Preserve the exact live prompt in the DB snapshot for reproducibility,
    # but never embed that role prompt inside the evaluator prompt. It contains
    # live-agent instructions such as "never correct grammar" that can conflict
    # with the analysis task even when nested as JSON data.
    analysis_case_data = dict(case_data)
    analysis_case_data.pop("system_prompt_snapshot", None)
    parts.append(f"""
{context_label} (use only observable, relevant facts when scoring):
{json.dumps(analysis_case_data, indent=2, ensure_ascii=False)}
""")

    if not everyday and case_data.get("active_complexity_modifier"):
        parts.append(
            "\nNOTE: During this session the simulated patient was secretly role-playing "
            "the following behavioral twist. Take it into account when judging the "
            "student's performance (e.g. reward detecting and adapting to it; do not "
            "penalize the student for information the patient deliberately withheld):\n"
            + case_data["active_complexity_modifier"]
        )

    if not everyday and case_data.get("patient_register") in ("everyday", "slang"):
        parts.append(
            "\nNOTE: The simulated patient was instructed to speak in deliberately colloquial / "
            "slang-heavy lay language. Reward the student for understanding it and for politely "
            "asking the patient to clarify unfamiliar expressions — do NOT treat such "
            "clarification requests as a weakness."
        )

    if not everyday and case_data.get("exam_mode"):
        parts.append(
            "\nEXAM PRACTICE SCORING NOTE: This is an AI-estimated practice score, not an "
            "official exam result. Score strictly from transcript evidence and the supplied "
            "rubric anchors. Do not infer competence from what the student probably meant. "
            "For checklist items, cite direct transcript evidence when passed; if evidence is "
            "missing, mark the item as not passed."
        )

    if case_data.get("ai_speaking_pace") in ("fast", "challenge"):
        parts.append(
            "\nNOTE: The live AI was instructed to speak faster than beginner speed. Reward the "
            "student for using safe listening strategies: asking for repetition, slowing down "
            "the speaker, clarifying numbers, and reading back key details. Do not penalize a "
            "polite clarification request as poor fluency."
        )

    if everyday:
        everyday_note = (
            "SURVIVAL ENGLISH NOTE" if is_survival_case(case_data)
            else "EVERYDAY ENGLISH NOTE"
        )
        parts.append(
            f"\n{everyday_note} — EVERYDAY SCORING: Score only the explicit everyday metric keys in "
            "the supplied rubric. Reward a response that fits the situation, including a concise "
            "answer, honest uncertainty, clarification, read-back, polite boundary, or natural "
            "exit. Do not require the learner to prolong a transactional exchange. Corrections "
            "and anki_cards must use useful everyday wording and must not introduce medical content."
        )

        learning_events = case_data.get("learning_events") or []
        transcript_reveals = sum(
            1 for event in learning_events
            if isinstance(event, dict)
            and event.get("event_type") == "transcript_reveal"
        )
        if transcript_reveals:
            parts.append(
                f"\nLISTENING ASSISTANCE NOTE: The learner revealed the most recent hidden AI "
                f"line {transcript_reveals} time(s). Do not count an answer made after a reveal "
                "as evidence of unaided listening comprehension. You may still credit the spoken "
                "response itself for naturalness and interaction, and should describe the help "
                "factually rather than penalizing or shaming the learner."
            )

    accent = case_data.get("listening_accent")
    if accent and accent != "us":
        accent_name = LISTENING_ACCENTS.get(accent, (accent, ""))[0]
        parts.append(
            f"\nNOTE: The live AI was instructed to use a {accent_name} English accent as "
            "listening training, although accent fidelity varies by voice provider. Reward the "
            "student for following the actual speech and for politely asking for repetition or "
            "clarification when needed — never treat those requests as a weakness."
        )

    if case_data.get("speech_style") in ("natural", "soft", "dense", "street"):
        parts.append(
            "\nNOTE: The live AI was instructed to use less textbook-like delivery (connected, "
            "soft, information-dense, or colloquial speech) as listening training. Reward "
            "comprehension-repair strategies ('sorry?', 'what was that?', asking the speaker "
            "to slow down) and understanding of casual expressions. Do not penalize "
            "clarification requests."
        )

    speed_history: list[float] = []
    try:
        speed_history.append(float(case_data.get("playback_speed") or 1.0))
    except (TypeError, ValueError):
        speed_history.append(1.0)
    for event in case_data.get("learning_events") or []:
        if not isinstance(event, dict) or event.get("event_type") != "playback_speed_change":
            continue
        try:
            speed_history.append(float(event.get("requested_speed")))
        except (TypeError, ValueError):
            continue
    playback_speed = max(speed_history)
    if playback_speed >= 1.2:
        speed_context = (
            "The requested speed changed during the session ("
            + " → ".join(f"{speed:.2f}x" for speed in speed_history)
            + ")."
            if len(speed_history) > 1 else
            f"The AI audio was played at a requested {playback_speed:.2f}x speed."
        )
        parts.append(
            f"\nNOTE: {speed_context} Playback used the "
            "backend's documented speed control and/or local pitch-preserving processing. This "
            "acoustic speed plan is deterministic and explicit, unlike prompt-level pace. Reward accurate "
            "understanding and natural requests to repeat, chunk, or confirm key details."
        )

    if not everyday and (case_data.get("clinical_chart") or case_data.get("chart_task")):
        parts.append(
            "\nCHART-TO-SPEECH SCORING NOTE: This session trained spoken conversion of visible "
            "chart data into clinical English. Score the learner on whether they accurately "
            "verbalized key chart facts, numbers, abnormal results, audience-appropriate register, "
            "and a clear next step or recommendation. Do not require hidden history-taking items "
            "unless the supplied checklist asks for them."
        )

    help_events = [
        event for event in (case_data.get("learning_events") or [])
        if isinstance(event, dict) and event.get("event_type") == "help_continue"
    ]
    if help_events:
        parts.append(
            f"\nLIVE LANGUAGE SUPPORT: The learner used ‘Help me continue’ "
            f"{len(help_events)} time(s). Do not shame or directly deduct points for using the "
            "scaffold. Do not treat the suggested question itself as unaided language retrieval; "
            "instead evaluate how naturally the learner delivered it, understood the answer, "
            "and continued the interaction. Suggest one concrete way to need less support next time."
        )

    aids = case_data.get("practice_aids")
    if aids:
        used = []
        if aids.get("open_book"):
            used.append(f"an open-book answer sheet ({aids.get('sections_revealed', 0)} section(s) revealed)")
        if aids.get("guided_script"):
            used.append("a guided script of model questions to read aloud")
        if aids.get("hints_used"):
            used.append(f"{aids['hints_used']} 'next question' hint(s)")
        parts.append(
            "\nPRACTICE AIDS: This was a deliberately scaffolded beginner session — the student used "
            + ", ".join(used) +
            ". Do NOT penalize reliance on these aids or missing information the aids made obvious. "
            "Focus feedback on spoken language quality, pronunciation-relevant phrasing, and rapport. "
            "Be encouraging, and suggest one concrete way to depend less on the scaffolding next time."
        )

    transcript_text = "\n".join(
        f"[Turn {t['turn_index']}] {t['role'].upper()}: {t['text']}"
        for t in transcript
    )
    parts.append(f"\nTRANSCRIPT:\n{transcript_text}\n")

    if eval_data.get("metrics"):
        parts.append(
            "\nSCORING RUBRIC ANCHORS:\n"
            + json.dumps(eval_data["metrics"], indent=2, ensure_ascii=False)
        )

    if "checklist" in sections and eval_data.get("checklist"):
        parts.append(
            "\nCHECKLIST (evaluate each item against transcript):\n"
            + json.dumps(eval_data["checklist"], indent=2, ensure_ascii=False)
        )

    if "ice_empathy" in sections and eval_data.get("empathy_markers"):
        parts.append(
            "\nEMPATHY MARKERS TO DETECT:\n"
            + json.dumps(eval_data["empathy_markers"], indent=2, ensure_ascii=False)
        )

    if self_scores:
        parts.append(
            "\nSTUDENT SELF-ASSESSMENT (include delta in output for comparison):\n"
            + json.dumps(self_scores, indent=2)
        )

    if eval_data.get("custom_criteria_prose"):
        parts.append(
            f"\nADDITIONAL EVALUATION CRITERIA:\n{eval_data['custom_criteria_prose']}"
        )

    if student_soap and not everyday:
        student_soap_str = json.dumps(student_soap, indent=2)
        parts.append(f"\n<STUDENT_SOAP>\nThe student wrote the following SOAP note. Compare it to your ideal SOAP note and include specific corrections for it in the `corrections` list.\n{student_soap_str}\n</STUDENT_SOAP>\n")

    if commitments and not everyday:
        commitment_lines = [
            {"id": c.get("id"), "commitment": c.get("text", ""),
             "focus_area": c.get("focus_area") or ""}
            for c in commitments if c.get("text")
        ]
        if commitment_lines:
            parts.append(DEBRIEF_COMMITMENT_SECTION.format(
                commitments_json=json.dumps(commitment_lines, indent=2, ensure_ascii=False)
            ))

    SCHEMA_KEYS_MAP = {
        "scores": "overall_scores",
        "checklist": "checklist_results",
        "history_completeness": "history_completeness",
        "ice_empathy": ["ice_elicited", "empathy_markers_found"],
        "soap_note": "soap_note",
        "corrections": "corrections",
        "anki_cards": "anki_cards",
        "summary": "summary_feedback"
    }

    schema_keys = []
    for sec in sections:
        mapped = SCHEMA_KEYS_MAP.get(sec)
        if isinstance(mapped, list):
            schema_keys.extend(mapped)
        elif mapped:
            schema_keys.append(mapped)
        else:
            schema_keys.append(sec)

    if commitments and not everyday and any(c.get("text") for c in commitments):
        schema_keys.append("commitment_results")

    parts.append(
        OUTPUT_SCHEMA_INSTRUCTION.format(
            sections_list=json.dumps(schema_keys),
            l1_guidance=l1_guidance(native_language),
            anki_primary_tag="everyday-english" if everyday else "medical-english",
            anki_secondary_choices=(
                "grammar|vocabulary|natural-phrasing"
                if everyday else
                "grammar|vocabulary|clinical-phrasing"
            ),
            anki_focus=(
                "language corrections and useful everyday responses, repair phrases, and natural wording"
                if everyday else
                "language corrections and useful clinical phrases"
            ),
        )
    )

    return "\n".join(parts)
