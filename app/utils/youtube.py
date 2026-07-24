import re

# Importing youtube-transcript-api pulls in its HTTP stack and costs roughly half
# a second on a typical cold start. Most learners never use this optional action,
# so create the client only when they actually press Fetch Transcript.
_api = None


def _get_api():
    global _api
    if _api is None:
        from youtube_transcript_api import YouTubeTranscriptApi

        _api = YouTubeTranscriptApi()
    return _api

def extract_video_id(url: str) -> str | None:
    if not url or not isinstance(url, str):
        return None
    url = url.strip()
    if not url:
        return None
    patterns = [
        r"(?:v=)([A-Za-z0-9_-]{11})",
        r"youtu\.be/([A-Za-z0-9_-]{11})",
        r"shorts/([A-Za-z0-9_-]{11})",
        r"embed/([A-Za-z0-9_-]{11})",
    ]
    for p in patterns:
        m = re.search(p, url)
        if m:
            return m.group(1)
    # If it's exactly 11 chars, treat as raw id
    if re.match(r"^[A-Za-z0-9_-]{11}$", url):
        return url
    return None

def fetch_transcript(video_id: str, lang_mode: str = "auto") -> str:
    api = _get_api()
    if lang_mode == "ko":
        transcript = api.fetch(video_id, languages=["ko"])
    elif lang_mode == "en":
        transcript = api.fetch(video_id, languages=["en"])
    else:  # auto
        transcript_list = api.list(video_id)

        # Collect manually created, then generated — excluding translated ones
        manual = []
        generated = []
        for t in transcript_list:
            if not t.is_generated:
                manual.append(t)
            else:
                generated.append(t)

        candidates = manual + generated
        if not candidates:
            from youtube_transcript_api import NoTranscriptFound

            raise NoTranscriptFound(video_id, [], {})

        # Prefer en, then ko, then anything
        chosen = None
        for t in candidates:
            if t.language_code == "en":
                chosen = t
                break
        
        if not chosen:
            for t in candidates:
                if t.language_code == "ko":
                    chosen = t
                    break
                    
        if chosen is None:
            chosen = candidates[0]

        transcript = chosen.fetch()

    return " ".join((snippet.get("text", "") if isinstance(snippet, dict) else getattr(snippet, "text", "")) for snippet in transcript)
