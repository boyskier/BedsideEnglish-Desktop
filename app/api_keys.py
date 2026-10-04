"""Single place that knows how API keys are stored and activated.

The app reads keys from ``os.environ`` (e.g. ``GEMINI_API_KEY``) and persists
them to the app-managed ``.env`` so they survive a restart. Both the onboarding
wizard and the Preferences window funnel through here so a key entered in either
place takes effect immediately *and* sticks — previously onboarding wrote keys
to a settings row nothing read, so first-run keys silently did nothing.
"""
from __future__ import annotations

import os

import config

# UI/provider name -> environment variable the rest of the app reads.
ENV_NAMES = {
    "gemini": "GEMINI_API_KEY",
    "anthropic": "ANTHROPIC_API_KEY",
    "openai": "OPENAI_API_KEY",
}


def apply_and_persist(
    keys: dict, source: str = "", *, track_event: bool = True
) -> bool:
    """Activate ``{ENV_NAME: value}`` for this process and persist to ``.env``.

    Empty values are ignored (we never clear an existing key by leaving a field
    blank). Returns True if the ``.env`` write succeeded (or there was nothing
    to write); False if the file could not be written (keys still apply for the
    running session via ``os.environ``).

    ``source`` labels where the key was entered ("onboarding" / "preferences" /
    "unlock_dialog") for the anonymous ``key_added`` funnel event — the
    demo-to-real conversion signal. Only the provider name and source are ever
    sent, never the key.
    """
    newly_added: list[str] = []
    to_write: dict[str, str] = {}
    for name, val in keys.items():
        val = (val or "").strip()
        if val:
            if not (os.environ.get(name, "") or "").strip():
                newly_added.append(name)
            os.environ[name] = val
            to_write[name] = val
    if not to_write:
        return True
    persisted = _persist_to_env(to_write)
    # A conversion is complete only once the key will survive a restart.
    # Never report success for a write that failed halfway through setup.
    if persisted and track_event:
        track_keys_added(newly_added, source)
    return persisted


def track_keys_added(env_names: list[str], source: str) -> None:
    """Anonymous funnel counter: WHICH provider got its first key and WHERE.

    Never the key itself (privacy contract, DESIGN_GROWTH.md §7)."""
    if not env_names:
        return
    try:
        from app import telemetry
        provider_by_env = {v: k for k, v in ENV_NAMES.items()}
        for env_name in env_names:
            provider = provider_by_env.get(env_name)
            if provider:
                telemetry.track("key_added", provider=provider,
                                source=(source or "unknown")[:24])
    except Exception:
        pass


def _persist_to_env(keys: dict) -> bool:
    """Write/update KEY=value lines in the app ``.env``, preserving other lines."""
    lines: list[str] = []
    if os.path.exists(config.ENV_PATH):
        try:
            with open(config.ENV_PATH, encoding="utf-8") as f:
                lines = f.read().splitlines()
        except OSError:
            lines = []

    remaining = dict(keys)
    for i, line in enumerate(lines):
        stripped = line.strip()
        if not stripped or stripped.startswith("#") or "=" not in stripped:
            continue
        name = stripped.split("=", 1)[0].strip()
        if name in remaining:
            lines[i] = f"{name}={remaining.pop(name)}"
    for name, val in remaining.items():
        lines.append(f"{name}={val}")

    try:
        os.makedirs(os.path.dirname(config.ENV_PATH), exist_ok=True)
        with open(config.ENV_PATH, "w", encoding="utf-8") as f:
            f.write("\n".join(lines) + "\n")
        return True
    except OSError:
        return False


def managed_key_values() -> dict[str, str]:
    """Return provider keys already stored in the app-managed ``.env``.

    This intentionally reads the file instead of ``os.environ``.  An OS-level
    key may be active for the current process without belonging to the app, and
    onboarding must not silently copy that secret into its own ``.env`` file.
    The small parser covers the plain/quoted assignments written by common
    ``.env`` tooling while ignoring unrelated entries.
    """
    known_names = set(ENV_NAMES.values())
    values: dict[str, str] = {}
    try:
        with open(config.ENV_PATH, encoding="utf-8") as f:
            lines = f.read().splitlines()
    except OSError:
        return values

    for line in lines:
        stripped = line.strip()
        if not stripped or stripped.startswith("#") or "=" not in stripped:
            continue
        if stripped.startswith("export "):
            stripped = stripped[7:].lstrip()
        name, value = stripped.split("=", 1)
        name = name.strip()
        if name not in known_names:
            continue
        value = value.strip()
        if len(value) >= 2 and value[0] == value[-1] and value[0] in ("'", '"'):
            value = value[1:-1]
        values[name] = value.strip()
    return values


def active_key(provider: str) -> str:
    """The currently active key for ``provider`` ('gemini'/'anthropic'/'openai')."""
    return (os.environ.get(ENV_NAMES.get(provider, ""), "") or "").strip()


def voice_key_missing(backend: str) -> bool:
    """True if the selected live voice ``backend`` needs an API key that is not
    set yet. Demo/mock backends never need a key."""
    if backend in ("demo", "mock"):
        return False
    provider = "openai" if backend == "openai" else "gemini"
    return not active_key(provider)


_PASTE_PREFIXES = ("GEMINI_API_KEY=", "GOOGLE_API_KEY=")


def normalize_pasted_gemini_key(value: str | None) -> str:
    """Strip the wrappers a copied key commonly arrives in.

    Clipboard contents often include an environment-variable prefix or the
    quotes around it, copied straight out of setup documentation. Those are
    harmless packaging, not part of the token, and rejecting them told the
    learner their perfectly good key was invalid.

    Internal whitespace is deliberately preserved so validation can still reject
    a genuinely mangled paste. Ported from the Android upstream (ledger LOG-28).
    """
    normalized = (value or "").strip()
    for prefix in _PASTE_PREFIXES:
        if normalized[:len(prefix)].upper() == prefix:
            normalized = normalized[len(prefix):].strip()
            break
    if len(normalized) >= 2 and normalized[0] == normalized[-1] and normalized[0] in "\"'":
        normalized = normalized[1:-1].strip()
    return normalized


def looks_like_gemini_key(value: str | None) -> bool:
    """Cheap offline format check (no network) for live onboarding feedback.

    Google AI Studio keys currently look like ``AIza...`` and are ~39 chars. We
    accept that, or any reasonably long whitespace-free token, so the check stays
    permissive if Google's format shifts.
    """
    v = normalize_pasted_gemini_key(value)
    if not v or any(ch.isspace() for ch in v):
        return False
    if v.startswith("AIza") and len(v) >= 30:
        return True
    return len(v) >= 30


def looks_like_openai_key(value: str | None) -> bool:
    """Same cheap offline check as :func:`looks_like_gemini_key`, for OpenAI.

    Current OpenAI keys start with ``sk-`` (project keys look like
    ``sk-proj-...``); any long whitespace-free token is also accepted so this
    does not break if the format shifts.
    """
    v = (value or "").strip()
    if not v or any(ch.isspace() for ch in v):
        return False
    if v.startswith("sk-") and len(v) >= 20:
        return True
    return len(v) >= 30


def looks_like_claude_key(value: str | None) -> bool:
    """Same cheap offline check, for Claude/Anthropic (``sk-ant-api03-...``)."""
    v = (value or "").strip()
    if not v or any(ch.isspace() for ch in v):
        return False
    if v.startswith("sk-ant-") and len(v) >= 20:
        return True
    return len(v) >= 30
