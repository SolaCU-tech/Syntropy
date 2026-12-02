"""The provider interface: the only way Syntropy talks to a language model (spec section 7).

Callers ask for JSON that matches a schema and get back the parsed object plus token counts.
Which company and model answer is a setting, so swapping Gemini for another provider never
changes the pipeline. Model output is untrusted: callers always validate it with Pydantic
and never execute it.
"""

from dataclasses import dataclass
from typing import Any, Protocol


class ProviderError(Exception):
    """The call failed. ``retryable`` errors (timeouts, rate limits, 5xx) may be tried again."""

    code = "provider_error"

    def __init__(self, message: str, *, retryable: bool = False):
        super().__init__(message)
        self.retryable = retryable


class ProviderRefused(ProviderError):
    """The provider blocked the request or the answer (for example a safety filter)."""

    code = "provider_refused"


class BadOutput(ProviderError):
    """The answer wasn't JSON, or didn't match the requested schema."""

    code = "bad_output"


@dataclass(frozen=True)
class JsonRequest:
    purpose: str  # "proposal", "qa", ... (recorded with the usage)
    system: str
    prompt: str
    schema: dict[str, Any]
    max_output_tokens: int = 8192
    temperature: float = 0.2


@dataclass(frozen=True)
class JsonResponse:
    data: Any
    provider: str
    model: str
    input_tokens: int
    output_tokens: int
    latency_ms: int = 0


class LLMProvider(Protocol):
    name: str
    model: str

    def generate_json(self, request: JsonRequest) -> JsonResponse: ...
