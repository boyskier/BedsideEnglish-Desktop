"""Declared voice-backend capabilities and deterministic speed planning.

Keep provider guarantees separate from prompt steering.  UI code should use
this registry instead of inferring capability from a backend name.
"""
from __future__ import annotations

import math
from dataclasses import dataclass


@dataclass(frozen=True)
class VoiceBackendCapabilities:
    backend: str
    display_name: str
    native_speed_min: float | None
    native_speed_max: float | None
    native_speed_turn_boundary_only: bool
    accent_control: str
    voice_control: str
    local_speed_buffering: str

    @property
    def has_native_speed(self) -> bool:
        return self.native_speed_min is not None and self.native_speed_max is not None


@dataclass(frozen=True)
class SpeedPlan:
    requested: float
    provider_speed: float
    local_speed: float
    buffer_full_turn: bool
    experimental: bool
    explanation: str


BACKEND_CAPABILITIES = {
    "openai": VoiceBackendCapabilities(
        backend="openai",
        display_name="OpenAI Realtime",
        native_speed_min=0.25,
        native_speed_max=1.5,
        native_speed_turn_boundary_only=True,
        accent_control="prompt_or_custom_voice",
        voice_control="built_in_or_custom_voice",
        local_speed_buffering="residual_above_native_limit",
    ),
    "gemini": VoiceBackendCapabilities(
        backend="gemini",
        display_name="Gemini Live",
        native_speed_min=None,
        native_speed_max=None,
        native_speed_turn_boundary_only=False,
        accent_control="prompt_best_effort",
        voice_control="prebuilt_voice",
        local_speed_buffering="streaming_jitter_buffer",
    ),
    "demo": VoiceBackendCapabilities(
        backend="demo",
        display_name="Typed demo",
        native_speed_min=None,
        native_speed_max=None,
        native_speed_turn_boundary_only=False,
        accent_control="none",
        voice_control="none",
        local_speed_buffering="none",
    ),
    "mock": VoiceBackendCapabilities(
        backend="mock",
        display_name="Mock",
        native_speed_min=None,
        native_speed_max=None,
        native_speed_turn_boundary_only=False,
        accent_control="none",
        voice_control="none",
        local_speed_buffering="none",
    ),
}


def capabilities_for(backend: str) -> VoiceBackendCapabilities:
    return BACKEND_CAPABILITIES.get(backend, BACKEND_CAPABILITIES["mock"])


def plan_playback_speed(backend: str, requested: float) -> SpeedPlan:
    """Split one learner-facing speed into provider and local components.

    OpenAI performs the supported 0.25x-1.5x adjustment server-side.  Above
    1.5x, local WSOLA supplies only the residual multiplier. Gemini has no
    documented native speed field, so incoming chunks are stretched locally
    behind a short jitter buffer. Speeds above 1.5x are deliberately labelled
    experimental regardless of backend.
    """
    try:
        requested = float(requested)
    except (TypeError, ValueError):
        # Desktop-local robustness: Kotlin's signature takes a Double so a
        # non-numeric value cannot reach it. Python's callers read a Tk var.
        requested = 1.0
    if math.isnan(requested):
        # Must be caught *before* clamping. `max(0.5, nan)` is 0.5 in Python
        # (every comparison with NaN is False, so the running max never
        # advances), which would silently drop a broken slider reading to the
        # slowest speed instead of the neutral one.
        return SpeedPlan(
            requested=1.0,
            provider_speed=1.0,
            local_speed=1.0,
            buffer_full_turn=False,
            experimental=False,
            explanation="Default speed due to NaN input",
        )
    requested = min(2.5, max(0.5, requested))
    experimental = requested > 1.5
    caps = capabilities_for(backend)

    if backend == "openai" and caps.has_native_speed:
        assert caps.native_speed_min is not None and caps.native_speed_max is not None
        provider = min(caps.native_speed_max, max(caps.native_speed_min, requested))
        local = requested / provider
        return SpeedPlan(
            requested=requested,
            provider_speed=provider,
            local_speed=local,
            buffer_full_turn=False,
            experimental=experimental,
            explanation=(
                "OpenAI native speed"
                if not experimental
                else "OpenAI 1.5x native speed plus experimental local residual"
            ),
        )

    if backend == "gemini":
        return SpeedPlan(
            requested=requested,
            provider_speed=1.0,
            local_speed=requested,
            buffer_full_turn=False,
            experimental=experimental,
            explanation="Low-latency streaming local speed; Gemini has no native speed field",
        )

    if backend == "demo":
        return SpeedPlan(
            requested=requested,
            provider_speed=1.0,
            local_speed=requested,
            buffer_full_turn=False,
            experimental=experimental,
            explanation="Demo backend local speed",
        )

    return SpeedPlan(
        requested=requested,
        provider_speed=1.0,
        local_speed=1.0,
        buffer_full_turn=False,
        experimental=experimental,
        explanation="No live audio output",
    )
