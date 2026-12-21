"""Pick the configured provider. Tests swap it with ``override_provider``."""

from collections.abc import Iterator
from contextlib import contextmanager

from django.conf import settings

from .base import (
    BadOutput,
    ImagePart,
    JsonRequest,
    JsonResponse,
    LLMProvider,
    ProviderError,
    ProviderRefused,
    RateLimited,
    Truncated,
)
from .fake import FakeProvider

_override: LLMProvider | None = None

__all__ = [
    "BadOutput",
    "Truncated",
    "FakeProvider",
    "ImagePart",
    "JsonRequest",
    "JsonResponse",
    "LLMProvider",
    "ProviderError",
    "ProviderRefused",
    "RateLimited",
    "get_provider",
    "override_provider",
]


def _model(purpose: str) -> str:
    if purpose in ("qa", "qa_investigate", "ledger_check"):
        return settings.AI_QA_MODEL
    if purpose in ("ask", "insight_phrasing", "anomaly_review"):
        return settings.AI_ASK_MODEL
    return settings.AI_PROPOSAL_MODEL


def get_provider(purpose: str) -> LLMProvider:
    """The provider for one purpose: the proposal and QA can use different models (ADR-05)."""
    if _override is not None:
        return _override
    name = settings.AI_PROVIDER
    if name == "gemini":
        from .gemini import GeminiProvider

        return GeminiProvider(
            api_key=settings.GEMINI_API_KEY,
            model=_model(purpose),
            timeout=settings.AI_REQUEST_TIMEOUT_SECONDS,
        )
    if name == "groq":
        from .groq import GroqProvider

        return GroqProvider(
            api_key=settings.GROQ_API_KEY,
            model=_model(purpose),
            reasoning_effort=settings.GROQ_REASONING_EFFORT,
        )
    if name == "fake":
        return FakeProvider()
    if name == "demo":
        # The end-to-end demo journey: Ask answers come from the Ask evaluation set's gold
        # queries (they fit the example retail workspace). Never in production.
        if not settings.DEBUG:
            raise ProviderError("AI_PROVIDER=demo only works with DJANGO_DEBUG=true.")
        from apps.ai.evaluation.ask_eval import _gold_responder

        return FakeProvider(_gold_responder, model="demo")
    raise ProviderError(f"Unknown AI_PROVIDER '{name}'")


@contextmanager
def override_provider(provider: LLMProvider) -> Iterator[LLMProvider]:
    global _override
    previous, _override = _override, provider
    try:
        yield provider
    finally:
        _override = previous
