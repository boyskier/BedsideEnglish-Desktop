"""Where a billed provider call announces itself — ledger LOG-31, socket for LOG-22.

Every Android service in ``api/`` calls ``ApiCostRecorder.record(...)`` after a
successful response, so the API-cost ledger sees *all* billed traffic and not
just the post-session analysis. That ledger — its table, its retention, its
screen — is **LOG-22**, and porting it here would be that item, not this one.

What this module does instead is preserve the call sites and the cost arithmetic
so LOG-22 has only a sink to write. Until it lands, :func:`record` computes the
cost and hands it to a sink that defaults to doing nothing; nothing is persisted
and nothing is lost that was not already absent.

``cost_usd`` is computed by the caller because the per-operation rates differ
(TTS is billed per character on OpenAI and per token on Gemini), exactly as in
Kotlin.
"""
from __future__ import annotations

from typing import Callable, Optional

#: ``(provider, model, operation, input_tokens, output_tokens, cost_usd, estimated)``
Sink = Callable[[str, str, str, int, int, float, bool], None]

_sink: Optional[Sink] = None


def set_sink(sink: Optional[Sink]) -> None:
    """Install the ledger writer. LOG-22's entry point; ``None`` restores the no-op."""
    global _sink
    _sink = sink


def record(
    provider: str,
    model: str,
    operation: str,
    input_tokens: int = 0,
    output_tokens: int = 0,
    cost_usd: float = 0.0,
    estimated: bool = False,
) -> None:
    """Announce one billed call. Never raises — a cost-ledger failure must not
    turn a successful provider response into an error for the learner."""
    if _sink is None:
        return
    try:
        _sink(provider, model, operation, input_tokens, output_tokens, cost_usd, estimated)
    except Exception:
        pass


def analysis_cost(provider: str, input_tokens: int, output_tokens: int, cached_tokens: int = 0) -> float:
    """Kotlin's ``CostTracker.computeAnalysisCost``, via the desktop's existing table.

    The desktop signature takes no ``model`` argument where Android's does; its
    prices are per-provider rather than per-model. That difference belongs to the
    cost tables (LOG-22), not to this transport layer, so the call is made with
    what the desktop function actually accepts.
    """
    from app.analysis.cost_tracker import compute_analysis_cost

    return compute_analysis_cost(provider, input_tokens, output_tokens, cached_tokens)
