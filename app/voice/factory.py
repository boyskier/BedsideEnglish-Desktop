import queue
from typing import Optional

from app.voice.base_client import VoiceClient
from app.db.queries import get_setting


def create_voice_client(
    ui_queue: queue.Queue,
    dev_mode: bool = False,
    mode: str = "encounter",
    session_case: Optional[dict] = None,
) -> VoiceClient:
    if dev_mode:
        from app.voice.mock_client import MockVoiceClient
        return MockVoiceClient(ui_queue, mode=mode, session_case=session_case)

    backend = get_setting("voice_backend", default="gemini")
    if backend == "demo":
        # User-facing keyless Demo: interactive so the learner types their own
        # replies and the post-session analysis runs on their real words.
        # The case_id is written by the demo intro dialog just before session start.
        from app.voice.mock_client import MockVoiceClient
        demo_case = get_setting("demo_case_id", "chest_pain")
        return MockVoiceClient(
            ui_queue,
            mode=mode,
            interactive=True,
            demo_case=demo_case,
            session_case=session_case,
        )
    if backend == "openai":
        from app.voice.openai_client import OpenAIRealtimeClient
        return OpenAIRealtimeClient(ui_queue)

    from app.voice.gemini_client import GeminiLiveClient
    return GeminiLiveClient(ui_queue)
