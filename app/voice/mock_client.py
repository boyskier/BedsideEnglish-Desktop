import asyncio
import copy
import queue
import re
import threading
from typing import Optional

from app.i18n import t
from app.voice.base_client import VoiceClient

# pyttsx3's Windows driver generates and disk-caches a comtypes wrapper module
# for SAPI5 the first time anything in the process calls pyttsx3.init() — that
# generation step is not documented as safe for two threads to enter at once,
# and multiple interactive mock sessions can each spawn their own TTS thread
# in quick succession. Serializing init() process-wide is cheap (it only ever
# blocks the rare case of two _speak_line calls truly overlapping) and turns
# a native access violation into, at worst, a few milliseconds of queuing.
_PYTTSX3_INIT_LOCK = threading.Lock()

# Warmup conversation — friendly peer, not a patient examiner.
MOCK_WARMUP_PARTNER_LINES = [
    "Hey! Really glad you're here. I remember how nerve-wracking those first US rotations felt — the English wasn't the problem, getting the words *out* under pressure was. So let's just chat. What brought you into medicine in the first place?",
    "That's a great reason. I felt the same pull. Tell me — do you have a patient encounter that you still think about? Could be any kind, doesn't have to be dramatic.",
    "That's really meaningful. And in terms of speaking English clinically — what feels hardest right now? Like, is it starting sentences, or keeping up with fast speakers, or something else?",
    "Totally makes sense. That 'freeze' feeling is real. One thing that helped me: just talking more, even imperfectly. Like right now — you're already doing it. Why the US specifically for residency?",
]

MOCK_WARMUP_USER_LINES = [
    "I have always been interested in helping people and I was drawn to the diagnostic side of medicine — figuring out what is wrong and making a plan.",
    "Yes, I remember a patient with chest pain who turned out to have a pulmonary embolism. I had to explain everything carefully and it was a challenge but also very rewarding.",
    "Honestly the hardest part for me is when I have to speak quickly in a group — like in ward rounds. My thoughts get ahead of my words and I freeze.",
    "I think the training quality and the exposure to diverse cases in the US is unmatched. I also want to push myself out of my comfort zone.",
]

MOCK_PATIENT_LINES = [
    "Hello, doctor. I've been having this chest pain since this morning and it's really worrying me.",
    "It's in the middle of my chest, quite severe, maybe a 7 out of 10. It doesn't really go anywhere specific.",
    "It started while I was just sitting watching TV. Nothing special was happening.",
    "My dad actually died of a heart attack when he was 62, so I'm honestly quite scared this might be the same thing.",
    "I thought it might be heartburn at first, so I took some antacids but they didn't help at all.",
    "I do smoke, yes. About a pack a day for the last 20 years. I know, I know...",
    "I have high blood pressure and diabetes. I take metformin and lisinopril.",
    "Honestly, I just want to know if it's serious and if there's something you can give me for the pain.",
    "Thank you doctor. I appreciate you explaining everything to me.",
]

MOCK_USER_LINES = [
    "Hello, my name is Dr. Kim. I can see this pain is worrying you, so I will ask a few questions and then explain the next steps.",
    "When did the pain start, and how strong is it from zero to ten?",
    "Does the pain move anywhere, like your arm, jaw, back, or shoulder?",
    "Do you have nausea, sweating, shortness of breath, or dizziness with the pain?",
    "What are you most worried this could be?",
    "Thank you for telling me. Because chest pain can sometimes be related to the heart, I would like to arrange an ECG and blood tests right away.",
]

MOCK_INTERVIEW_LINES = [
    "Thank you for coming in today. Before we start formally, can I ask — how are you feeling?",
    "Interesting background. Can you elaborate on what specifically drew you to internal medicine over other specialties?",
    "That's a compelling reason. Tell me about a challenging clinical case you managed — walk me through your thinking.",
    "Good. And how did you communicate that uncertainty to the patient?",
    "What would your peers say is your biggest area for development as a clinician?",
    "Fair enough. Why this program specifically? What do you know about us?",
    "Any questions for me about the program?",
]

MOCK_INTERVIEW_USER_LINES = [
    "Thank you for having me. I am excited to discuss how my clinical background and growth mindset fit your program.",
    "Internal medicine attracts me because it combines diagnostic reasoning, continuity, and teamwork with patients who have complex conditions.",
    "One challenging case was a patient with pneumonia who was not improving. I reviewed the data, asked for senior input, and learned to escalate earlier.",
    "I told the patient honestly that we were reassessing the plan and that I would update them after discussing with my senior.",
]

# Non-medical fallback replies for --dev and the keyless typed demo. The
# concrete Survival opener is supplied by the session snapshot below.
MOCK_SURVIVAL_USER_LINES = [
    "Oh, that caught me off guard. Give me a second to think.",
    "I think I can help with that. What exactly do you need?",
    "Sorry, could you say that last part once more?",
    "Okay, that makes sense. Here is what I would do.",
]

MOCK_LOUNGE_USER_LINES = [
    "Yeah, I have a few minutes. What made you bring that up?",
    "That is interesting. I see it a little differently, though.",
    "For me, the main issue is how it affects people in everyday life.",
    "Good point. Let me think about the best way to explain my view.",
]

# ── Shortness of Breath demo case (Mrs. Chen, 45F) ──────────────────────────
MOCK_SOB_PATIENT_LINES = [
    "Doctor, I've been struggling to breathe for the past three days. It just keeps getting worse and I'm really worried.",
    "My breathing is fine when I'm sitting still, but as soon as I climb stairs or walk fast, I get very breathless. At night it's been hard to sleep lying flat.",
    "It started with a mild cough — I thought it was just a cold. But then the breathlessness came on and I've been coughing up some yellowish stuff.",
    "There is some chest tightness on both sides. It's not a stabbing pain, more like pressure, and it gets a bit worse when I take a deep breath.",
    "I take amlodipine for blood pressure — been on it for two years. No allergies that I know of.",
    "I was admitted with pneumonia about five years ago. Other than that, nothing major.",
    "I don't smoke now — I quit about ten years ago. But I did work in a textile factory for nearly fifteen years.",
    "My husband told me to come in sooner, but I didn't want to bother anyone. I'm just scared it's something with my heart again.",
    "Thank you, doctor. I really appreciate you explaining everything. When do you think the results will be back?",
]

MOCK_SOB_USER_LINES = [
    "Hello Mrs. Chen, I'm Dr. Lee. I can see you're quite breathless — please don't worry, I'll ask a few questions and we'll figure this out together.",
    "Can you describe the breathlessness a bit more? Is it there all the time, or does lying flat make it worse? And does anything relieve it?",
    "On a scale of zero to ten, how severe is your shortness of breath right now, and did anything trigger it when it started three days ago?",
    "Do you have any chest pain, swollen ankles, fever, or are you coughing up anything?",
    "Are you on any medications, and do you have any significant medical or smoking history I should know about?",
    "Thank you — I'd like to listen to your chest and check your oxygen levels. Given your history, I want to rule out a chest infection and other causes, so I'll arrange some blood tests and a chest X-ray.",
]

# ── Abdominal Pain demo case (Mr. Patel, 35M) ────────────────────────────────
MOCK_ABD_PATIENT_LINES = [
    "Doctor, I've got this terrible pain in my right side — it started last night and it's been getting worse. My wife made me come in.",
    "It started around my belly button and then moved down here to the right. Right now I'd say it's an eight out of ten.",
    "It's pretty constant — but it gets sharper when I move or cough. I've been walking hunched over because it hurts a bit less that way.",
    "Yes, I've been feeling sick since last night and I vomited twice this morning. And I've had a mild fever — my wife checked and it was 38.2.",
    "I haven't opened my bowels since yesterday, which is unusual for me. And I haven't passed gas since the pain started either.",
    "I've never had anything like this before. My grandfather had his appendix out — is that what I might have, doctor?",
    "I haven't eaten since yesterday lunchtime. I just can't face food right now.",
    "I'm just worried it's going to burst or something. I've heard bad stories. How quickly can you help me?",
    "That's a relief to hear. Thank you doctor. I'll do whatever you say — just please make it better.",
]

MOCK_ABD_USER_LINES = [
    "Hello Mr. Patel, I'm Dr. Kim. I can see you're in a lot of pain — we're going to sort this out quickly. Can you point to exactly where it hurts most right now?",
    "When exactly did the pain start, and did it begin here on the right or did it start somewhere else and move?",
    "Is the pain constant or does it come in waves? And does anything make it better or worse — like eating, moving, or pressing on it?",
    "Do you have any nausea, vomiting, fever, or changes in your bowels or urine?",
    "Have you had anything similar before, or any previous abdominal surgery? Any medical conditions or medications I should know about?",
    "Thank you. I need to examine your abdomen now. Given your symptoms, I'm concerned this could be appendicitis, so I'd like to arrange urgent blood tests and an ultrasound right away.",
]

# Metadata used by the demo intro dialog to present cases to the user.
DEMO_CASES = [
    {
        "id": "chest_pain",
        "label": "Chest Pain — Mr. Johnson (58M)",
        "emoji": "🫀",
        "description": "Substernal chest pain × 2 hours. Possible ACS.",
        "focus": "OPQRST, ICE, cardiac risk factors",
        "patient_lines": MOCK_PATIENT_LINES,
        "user_lines": MOCK_USER_LINES,
    },
    {
        "id": "dyspnea",
        "label": "Breathlessness — Mrs. Chen (45F)",
        "emoji": "🫁",
        "description": "Progressive dyspnea × 3 days with productive cough.",
        "focus": "Respiratory history, ICE, occupational exposure",
        "patient_lines": MOCK_SOB_PATIENT_LINES,
        "user_lines": MOCK_SOB_USER_LINES,
    },
    {
        "id": "abdominal_pain",
        "label": "Abdominal Pain — Mr. Patel (35M)",
        "emoji": "🩺",
        "description": "Acute RLQ pain × 12 hours, migrated from peri-umbilical.",
        "focus": "Surgical abdomen, OPQRST, differentials",
        "patient_lines": MOCK_ABD_PATIENT_LINES,
        "user_lines": MOCK_ABD_USER_LINES,
    },
]


# ── Script selection (ledger LOG-29f) ────────────────────────────────────────
# Pure mirrors of MockVoiceClient.kt's companion object. Module-level and free of
# instance state on purpose: Kotlin's `pickScript` is a pure function, and the
# instance-state version this replaced could keep a previous connect()'s warm-up
# lines alive across a second connect() on the same object.

SURVIVAL_FALLBACK_RAPID = [
    "Quick question: what are you doing right after this?",
    "What is the last thing you bought that was actually worth it?",
    "Coffee, tea, or neither today?",
]
SURVIVAL_FALLBACK_OPENER = (
    "Hey, sorry to bother you for a second—could you help me with something?"
)
SURVIVAL_FALLBACK_FOLLOWUPS = [
    "Oh, really? What happened after that?",
    "Wait, could you walk me through what you mean?",
    "Got it. So what do you want to do next?",
]



# The demo table's real-case column, so the client can recover the id Kotlin is
# given. Imported lazily inside a function would run on every construction; the
# table is three fixed rows.
def _demo_real_ids() -> dict:
    from app.analysis.demo_tour import DEMO_CASE_PATIENT_FILE

    return {demo: real for demo, (_folder, real) in DEMO_CASE_PATIENT_FILE.items()}


class _LazyRealIds(dict):
    def get(self, key, default=None):
        if not self:
            self.update(_demo_real_ids())
        return dict.get(self, key, default)


DEMO_CASE_PATIENT_FILE_REAL_ID = _LazyRealIds()


def prompt_opener(system_prompt: str) -> str:
    match = re.search(r'Open with:\s*"([^"]+)"', system_prompt or "", re.IGNORECASE)
    return match.group(1).strip() if match else ""


def prompt_rapid_questions(system_prompt: str) -> list[str]:
    return [
        text.strip()
        for text in re.findall(r'^\s*-\s*"([^"]+)"', system_prompt or "", re.MULTILINE)
        if text.strip()
    ]


def _json_string_list(case: dict, key: str) -> list[str]:
    return [
        str(value).strip()
        for value in (case.get(key) or [])
        if str(value).strip()
    ]


def survival_script(case: dict, system_prompt: str = "") -> list[str]:
    """The Survival partner's scripted lines for one case."""
    case = case or {}
    rapid = case.get("scenario_type") == "rapid_fire"
    samples = _json_string_list(case, "question_samples")
    if rapid and not samples:
        samples = prompt_rapid_questions(system_prompt)
    if rapid:
        return samples[:5] or list(SURVIVAL_FALLBACK_RAPID)
    # `.strip()` before the fallback test, not after choosing: a whitespace-only
    # `opener` is an absent opener, and Python's `or` would otherwise accept it
    # as present and skip the system prompt's own opener entirely.
    opener = str(case.get("opener") or "").strip() or prompt_opener(system_prompt)
    lines = [opener or SURVIVAL_FALLBACK_OPENER]
    lines.extend(
        topic if topic.endswith(("?", ".", "!")) else f"What about {topic}?"
        for topic in _json_string_list(case, "followups")[:3]
    )
    lines.extend(SURVIVAL_FALLBACK_FOLLOWUPS)
    return lines


# Free Talk's partner speaks one short line per turn; the offline demo keeps to
# the same brief so the mode feels the same without a key.
MOCK_FREE_TALK_LINES = (
    "Hey! So, what's on your mind today?",
    "Oh, nice. Tell me more?",
    "Really? Why's that?",
    "Ha, I see. And then what?",
    "How did that feel?",
    "Interesting. Anything else?",
)


def lounge_script(case: dict) -> list[str]:
    """The Lounge partner's scripted lines, by scenario type."""
    scenario_type = (case or {}).get("scenario_type", "casual")
    if scenario_type == "free_talk":
        return list(MOCK_FREE_TALK_LINES)
    if scenario_type == "debate":
        return [
            "All right, I’ll take the other side. What is your strongest reason for your view?",
            "But does that still hold if the situation affects people very differently?",
            "What evidence would actually make you change your mind?",
        ]
    if scenario_type == "article":
        return [
            "So, what stood out to you most in what you just read or watched?",
            "Was there any claim you found convincing—or hard to believe?",
            "Why do you think that part matters in real life?",
        ]
    if scenario_type == "conflict":
        return [
            "Can we talk for a minute? I’m frustrated about how that situation was handled.",
            "I needed a clearer update earlier. What happened from your side?",
            "Okay, what can we agree to do differently next time?",
        ]
    return [
        "Hey, perfect timing—I needed a quick break. How’s your day been so far?",
        "No way. What was the most unexpected part?",
        "So what are you doing once you’re done here today?",
    ]


# `KmleCpx.SESSION_MODE`, spelled out so this module needs no analysis import at load time.
KMLE_MODE = "kmle_cpx"


def is_warmup_prompt(mode: str, system_prompt: str) -> bool:
    """The warm-up peer ("Alex") is detected from the resolved system prompt."""
    lowered = (system_prompt or "").lower()
    return mode == "encounter" and (
        "warmup" in lowered or "warm-up" in lowered
        or "alex" in lowered or "warm," in lowered
    )


def lines_for_case_id(case_id: str) -> list[str]:
    """The scripted patient for one *real* case id, chest pain when unknown.

    Same two-step resolution as Kotlin: real case id → demo case id → lines.
    An id that is not one of the three scripted demos falls back to chest pain
    rather than to silence, because the keyless demo has to say something.
    """
    from app.analysis.demo_tour import demo_case_id_for_real_case_id

    demo_id = demo_case_id_for_real_case_id(case_id or "") or "chest_pain"
    demo = next((c for c in DEMO_CASES if c["id"] == demo_id), DEMO_CASES[0])
    return list(demo["patient_lines"])


def pick_script(
    mode: str, case_id: str, case: dict, system_prompt: str = "",
) -> list[str]:
    """Which scripted lines this session gets. Mirror of Kotlin's `pickScript`.

    `case_id` is the **real** case id the session is running, exactly as in
    Kotlin — not the demo case id. The two are different keys (`cardio_001` vs
    `chest_pain`) and only the real one is available at both call sites.
    """
    if is_warmup_prompt(mode, system_prompt):
        return list(MOCK_WARMUP_PARTNER_LINES)
    if mode == "interview":
        return list(MOCK_INTERVIEW_LINES)
    if mode == "survival":
        return survival_script(case, system_prompt)
    if mode == "lounge":
        return lounge_script(case)
    if mode == KMLE_MODE:
        # Korean CPX (`MockVoiceClient.MOCK_KMLE_PATIENT_LINES`): the track runs offline too.
        from app.analysis.kmle_session import MOCK_PATIENT_LINES
        return list(MOCK_PATIENT_LINES)
    return lines_for_case_id(case_id)


class MockVoiceClient(VoiceClient):
    def __init__(
        self,
        ui_queue: queue.Queue,
        mode: str = "encounter",
        interactive: bool = False,
        demo_case: str = "chest_pain",
        session_case: Optional[dict] = None,
    ):
        super().__init__(ui_queue)
        self.mode = mode
        # interactive=True → the user-facing keyless Demo: the patient/interviewer
        # is scripted but the USER types their own replies, so the post-session
        # analysis runs on the user's real words. interactive=False keeps the old
        # auto-played "movie" used by --dev and the unit tests.
        self.interactive = interactive
        self._running = False
        self._turn_index = 0
        self._resp_idx = 0
        self._warmup_mode = False
        self._tts_thread: Optional[threading.Thread] = None
        self.session_case = copy.deepcopy(session_case or {})

        self._demo_case = demo_case
        # Kotlin's mock is handed the real case id and resolves the demo case
        # itself. The desktop factory is handed the `demo_case_id` setting, so
        # the real id is recovered here — from the live session case where there
        # is one, otherwise from the demo table — and everything downstream
        # takes the same input Kotlin takes.
        self._case_id = (
            str(self.session_case.get("id") or "")
            or DEMO_CASE_PATIENT_FILE_REAL_ID.get(demo_case, "")
        )
        # The partner's lines are chosen by the pure `pick_script`; the learner's
        # side is the desktop-only auto-played movie (--dev and the unit tests),
        # which Android has no harness for and marks N/A.
        self._lines = pick_script(mode, self._case_id, self.session_case)
        self._user_lines = self._auto_user_lines(mode, demo_case)

    @staticmethod
    def _prompt_opener(system_prompt: str) -> str:
        match = re.search(r'Open with:\s*"([^"]+)"', system_prompt or "", re.IGNORECASE)
        return match.group(1).strip() if match else ""

    @staticmethod
    def _prompt_rapid_questions(system_prompt: str) -> list[str]:
        return [
            text.strip()
            for text in re.findall(r'^\s*-\s*"([^"]+)"', system_prompt or "", re.MULTILINE)
            if text.strip()
        ]

    @classmethod
    def _survival_script(
        cls, case: dict, system_prompt: str = ""
    ) -> tuple[list[str], list[str]]:
        rapid = case.get("scenario_type") == "rapid_fire"
        samples = [
            str(question).strip()
            for question in case.get("question_samples", [])
            if str(question).strip()
        ]
        if rapid and not samples:
            samples = cls._prompt_rapid_questions(system_prompt)
        if rapid:
            lines = samples[:5] or [
                "Quick question: what are you doing right after this?",
                "What is the last thing you bought that was actually worth it?",
                "Coffee, tea, or neither today?",
            ]
        else:
            opener = str(case.get("opener") or cls._prompt_opener(system_prompt)).strip()
            lines = [
                opener
                or "Hey, sorry to bother you for a second—could you help me with something?"
            ]
            followups = [
                str(value).strip()
                for value in case.get("followups", [])
                if str(value).strip()
            ]
            lines.extend(
                topic if topic.endswith(("?", ".", "!")) else f"What about {topic}?"
                for topic in followups[:3]
            )
            lines.extend([
                "Oh, really? What happened after that?",
                "Wait, could you walk me through what you mean?",
                "Got it. So what do you want to do next?",
            ])
        return lines, list(MOCK_SURVIVAL_USER_LINES)

    @staticmethod
    def _lounge_script(case: dict) -> tuple[list[str], list[str]]:
        scenario_type = case.get("scenario_type", "casual")
        if scenario_type == "free_talk":
            lines = list(MOCK_FREE_TALK_LINES)
        elif scenario_type == "debate":
            lines = [
                "All right, I’ll take the other side. What is your strongest reason for your view?",
                "But does that still hold if the situation affects people very differently?",
                "What evidence would actually make you change your mind?",
            ]
        elif scenario_type == "article":
            lines = [
                "So, what stood out to you most in what you just read or watched?",
                "Was there any claim you found convincing—or hard to believe?",
                "Why do you think that part matters in real life?",
            ]
        elif scenario_type == "conflict":
            lines = [
                "Can we talk for a minute? I’m frustrated about how that situation was handled.",
                "I needed a clearer update earlier. What happened from your side?",
                "Okay, what can we agree to do differently next time?",
            ]
        else:
            lines = [
                "Hey, perfect timing—I needed a quick break. How’s your day been so far?",
                "No way. What was the most unexpected part?",
                "So what are you doing once you’re done here today?",
            ]
        return lines, list(MOCK_LOUNGE_USER_LINES)

    async def connect(self, system_prompt: str, voice_config: dict) -> None:
        self._running = True
        self._turn_index = 0
        self._resp_idx = 0
        # The warm-up persona and the Survival opener are only knowable once the
        # system prompt is resolved, so the script is chosen here, not in
        # __init__ — and chosen outright rather than patched, so a second
        # connect() on the same object cannot inherit the previous script.
        self._warmup_mode = is_warmup_prompt(self.mode, system_prompt)
        self._lines = pick_script(
            self.mode, self._case_id, self.session_case, system_prompt
        )
        if self._warmup_mode:
            self._user_lines = list(MOCK_WARMUP_USER_LINES)
        if self.interactive:
            # Typed demo: voice only the scripted opening line, then wait for the
            # user to type. submit_user_text() drives each subsequent exchange.
            partner = (
                t("demo.status_partner", "scripted conversation partner")
                if self.mode in {"survival", "lounge"} or self._warmup_mode
                else t("demo.status_patient", "scripted patient")
            )
            self.emit({
                "type": "status",
                "text": "체험 환자 · 아래에 질문을 입력하세요" if self.mode == KMLE_MODE else t(
                    "demo.status_typing",
                    "DEMO — {partner} · type your replies below",
                    partner=partner,
                ),
            })
            self._emit_next_ai_line()
        else:
            self.emit({"type": "status", "text": "DEV MODE — scripted demo (no API calls)"})
            asyncio.create_task(self._feed_lines())

    async def _feed_lines(self) -> None:
        role = "interviewer" if self.mode == "interview" else "patient"
        for idx, line in enumerate(self._lines):
            if not self._running:
                break
            await asyncio.sleep(2.5)
            self.emit({
                "type": "transcript",
                "role": role,
                "turn_index": self._turn_index,
                "text": line,
            })
            self._turn_index += 1
            if idx < len(self._user_lines):
                await asyncio.sleep(1.1)
                self.emit({
                    "type": "transcript",
                    "role": "user",
                    "turn_index": self._turn_index,
                    "text": self._user_lines[idx],
                })
                self._turn_index += 1
        if self._running:
            await asyncio.sleep(2.0)
            self.emit({"type": "session_end"})

    @staticmethod
    def _auto_user_lines(mode: str, demo_case: str) -> list[str]:
        """The learner's scripted half of the auto-played movie (desktop-only)."""
        if mode == "interview":
            return list(MOCK_INTERVIEW_USER_LINES)
        if mode == "survival":
            return list(MOCK_SURVIVAL_USER_LINES)
        if mode == "lounge":
            return list(MOCK_LOUNGE_USER_LINES)
        if mode == KMLE_MODE:
            from app.analysis.kmle_session import MOCK_LEARNER_LINES
            return list(MOCK_LEARNER_LINES)
        demo = next((c for c in DEMO_CASES if c["id"] == demo_case), DEMO_CASES[0])
        return list(demo["user_lines"])

    async def send_audio_chunk(self, chunk: bytes) -> None:
        pass

    async def send_text(self, text: str) -> None:
        """The contract's typed-turn entry point (Kotlin `sendText`).

        The tk main thread already has a synchronous path into this client, so
        this defers to it rather than duplicating the logic: what the contract
        needs is that *every* backend answers `send_text`, not that they all
        reach the transport the same way.
        """
        self.submit_user_text(text)

    async def close(self) -> None:
        self._running = False
        self.emit({"type": "status", "text": "Mock session closed"})

    def emit_user_turn(self, text: str) -> None:
        self.emit({
            "type": "transcript",
            "role": "user",
            "turn_index": self._turn_index,
            "text": text,
        })
        self._turn_index += 1

    def _emit_next_ai_line(self) -> None:
        """Emit the next scripted patient/interviewer line (interactive demo).

        When the script is exhausted, nudge the user to end the session so they
        get their feedback rather than looping silently."""
        if not self._running:
            return
        role = "interviewer" if self.mode == "interview" else "patient"
        if self._resp_idx < len(self._lines):
            line = self._lines[self._resp_idx]
            self._resp_idx += 1
            self.emit({
                "type": "transcript",
                "role": role,
                "turn_index": self._turn_index,
                "text": line,
            })
            self._turn_index += 1
            self._speak_line(line)
        else:
            self.emit({
                "type": "status",
                "text": (
                    "체험 환자의 대사가 끝났어요 — '진료 종료 및 채점'을 누르세요."
                    if self.mode == KMLE_MODE
                    else "The conversation script is complete — click ■ End & Analyze for your feedback."
                    if self.mode in {"survival", "lounge"}
                    else "The patient has shared everything — click ■ End & Analyze for your feedback."
                ),
            })

    def _speak_line(self, text: str) -> None:
        """Read a patient line aloud via Windows TTS (pyttsx3). Non-blocking.

        Only active in the user-facing interactive demo. If the previous line
        is still playing, it is allowed to finish — this call is skipped rather
        than queued, since patient turns are already visible in the transcript."""
        if not self.interactive:
            return
        if self.mode == KMLE_MODE:
            # The system voices pyttsx3 finds are English; they would read Korean as noise.
            return
        if self._tts_thread and self._tts_thread.is_alive():
            return  # previous line still playing — skip rather than overlap
        def _run() -> None:
            # pyttsx3's Windows driver talks to SAPI5 through comtypes, and
            # every thread that touches a COM object must initialize its own
            # apartment first — without this, comtypes can garbage-collect a
            # COM object from a thread that never joined an apartment at all,
            # which segfaults the interpreter (an intermittent native access
            # violation, not a catchable Python exception) rather than raising.
            try:
                import comtypes
                comtypes.CoInitialize()
            except Exception:
                pass
            try:
                import pyttsx3
                with _PYTTSX3_INIT_LOCK:
                    engine = pyttsx3.init()
                engine.setProperty("rate", 158)
                voices = engine.getProperty("voices")
                # Try a female voice for variety — on Windows SAPI5, index 1 is
                # usually Microsoft Zira (female). Fall back silently if absent.
                if voices and len(voices) > 1:
                    engine.setProperty("voice", voices[1].id)
                engine.say(text)
                engine.runAndWait()
                engine.stop()
            except Exception:
                pass
            finally:
                try:
                    import comtypes
                    comtypes.CoUninitialize()
                except Exception:
                    pass
        self._tts_thread = threading.Thread(target=_run, daemon=True)
        self._tts_thread.start()

    def submit_user_text(self, text: str) -> None:
        """Record a typed user turn, then voice the scripted reply after a beat.

        Drives the keyless typed Demo so the post-session analysis runs on the
        user's OWN words. Safe to call from the UI thread — it only enqueues
        events. The reply is scheduled on a short timer so the exchange reads as
        a turn-by-turn conversation rather than both lines appearing at once."""
        text = (text or "").strip()
        if not text or not self._running:
            return
        self.emit_user_turn(text)
        if self.interactive:
            threading.Timer(0.55, self._emit_next_ai_line).start()


MOCK_ANALYSIS_RESULT = {
    # 0-100, like the real analysis schema (LOG-32) — a 0-10 mock rendered
    # as "7/100" in --dev and hid scale bugs instead of exposing them.
    "overall_scores": {
        "grammar": 75.0,
        "medical_accuracy": 80.0,
        "clinical_reasoning": 70.0,
        "communication_fluency": 65.0,
    },
    "checklist_results": [
        {"item": "onset and duration elicited", "required": True, "passed": True, "evidence": "asked about when it started"},
        {"item": "character and severity (1-10 scale)", "required": True, "passed": True, "evidence": "asked severity 1 to 10"},
        {"item": "radiation or spread asked", "required": True, "passed": True, "evidence": "asked if it goes anywhere"},
        {"item": "alleviating and aggravating factors", "required": True, "passed": True, "evidence": "asked about antacids"},
        {"item": "associated symptoms explored", "required": True, "passed": False, "evidence": None},
        {"item": "ICE explored — ideas", "required": True, "passed": True, "evidence": "asked what patient thinks is going on"},
        {"item": "ICE explored — concerns", "required": True, "passed": True, "evidence": "explored fear of heart attack"},
        {"item": "ICE explored — expectations", "required": True, "passed": False, "evidence": None},
    ],
    "history_completeness": 0.72,
    "ice_elicited": True,
    "empathy_markers_found": [
        "acknowledged patient concern explicitly",
        "used patient's name at least once",
    ],
    "soap_note": {
        # The six history-taking subsections, with two areas deliberately left
        # unasked: --dev has to show what the "Not elicited" marker actually
        # looks like, and a mock where the learner covered everything would
        # hide the one distinction the note exists to make.
        "subjective": {
            "cc": "Chest pain for 2 hours.",
            "hpi": "58M with substernal chest pain 7/10, non-radiating, onset at rest, no relief with antacids.",
            "pmhx": "HTN, T2DM; remainder not elicited",
            "fhx": "Father had an MI at 62.",
            "shx": "20 pack-year smoker; denies alcohol use",
            "ros": "",
        },
        "objective": "Pending examination and investigations (ECG, troponins, CXR).",
        "assessment": "ACS until proven otherwise. DDx: STEMI/NSTEMI, unstable angina, aortic dissection.",
        "plan": "ECG, troponin x2, aspirin 325mg, IV access, cardiology consult, NPO.",
    },
    "corrections": [
        {
            "turn_index": 2,
            "original": "Can you tell me about the pain, where exactly is it?",
            "corrected": "Could you describe the pain for me — where exactly do you feel it?",
            "explanation": "More open-ended phrasing invites a fuller patient narrative. 'Could you describe' is softer and more patient-centred than 'Can you tell me about'.",
            "category": "register",
        }
    ],
    "anki_cards": [
        {
            "front": "What is the SOCRATES mnemonic used for in history-taking?",
            "back": "Site, Onset, Character, Radiation, Associations, Time/duration, Exacerbating/relieving factors, Severity",
            "tags": ["medical-english", "clinical-phrasing"],
        },
        {
            "front": "How do you ask about ICE in a clinical encounter?",
            "back": "Ideas: 'What do you think might be causing this?' / Concerns: 'What worries you most about this?' / Expectations: 'What were you hoping we might do for you today?'",
            "tags": ["medical-english", "clinical-phrasing"],
        },
        {
            "front": "Give a natural phrase to transition to asking about social history.",
            "back": "'I'd like to ask a few questions about your lifestyle, if that's okay. Do you smoke or drink alcohol?'",
            "tags": ["medical-english", "vocabulary"],
        },
    ],
    "summary_feedback": (
        "Good systematic approach to the chest pain history. Strengths: you explored ICE effectively and showed empathy towards the patient's fear of a heart attack. "
        "Areas for improvement: remember to explore associated symptoms more fully (nausea, diaphoresis, dyspnoea) and always close by asking about the patient's expectations. "
        "Your medical terminology was accurate and your communication was mostly fluent — work on reducing filler phrases like 'um' and 'so'. "
        "For a patient presenting with possible ACS, always verbalize your priority differential early in the encounter."
    ),
}
