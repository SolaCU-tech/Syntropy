"""The provider interface: the only way Syntropy talks to a language model (spec section 7).

Callers ask for JSON that matches a schema and get back the parsed object plus token counts.
Which company and model answer is a setting, so swapping Gemini for another provider never
changes the pipeline. Model output is untrusted: callers always validate it with Pydantic
and never execute it.
"""

import re
from dataclasses import dataclass
from typing import Any, Protocol


class ProviderError(Exception):
    """The call failed. ``retryable`` errors (timeouts, rate limits, 5xx) may be tried again."""

    code = "provider_error"

    def __init__(self, message: str, *, retryable: bool = False, retry_after: float | None = None):
        super().__init__(message)
        self.retryable = retryable
        # Seconds the provider asked us to wait before trying again (rate limits).
        self.retry_after = retry_after


class RateLimited(ProviderError):
    """Too many requests or tokens for now (HTTP 429). Always worth waiting and retrying."""

    code = "rate_limited"

    def __init__(self, message: str, *, retry_after: float | None = None):
        super().__init__(message, retryable=True, retry_after=retry_after)


def retry_after_seconds(headers, message: str = "") -> float | None:
    """How long a 429 asks us to wait: the Retry-After header, else "try again in 7.5s"."""
    value = headers.get("retry-after") if headers is not None else None
    if value:
        try:
            return max(0.0, float(value))
        except ValueError:
            pass
    match = re.search(r"(?:try again in|retry in)\s+(?:(\d+)m)?(\d+(?:\.\d+)?)(ms|s)", message)
    if match:
        minutes, amount, unit = match.groups()
        seconds = float(amount) / (1000 if unit == "ms" else 1)
        return seconds + 60 * int(minutes or 0)
    return None


class ProviderRefused(ProviderError):
    """The provider blocked the request or the answer (for example a safety filter)."""

    code = "provider_refused"


class BadOutput(ProviderError):
    """The answer wasn't JSON, or didn't match the requested schema."""

    code = "bad_output"


class Truncated(BadOutput):
    """The answer hit the output-token limit and was cut off. Reasoning models spend part of
    that limit thinking, so the client retries with a bigger one."""

    code = "truncated"


@dataclass(frozen=True)
class ImagePart:
    """A picture sent with the prompt, such as a photo of a ledger page (Phase 7)."""

    mime: str  # image/jpeg, image/png or image/webp
    data: bytes


@dataclass(frozen=True)
class JsonRequest:
    purpose: str  # "proposal", "qa", ... (recorded with the usage)
    system: str
    prompt: str
    schema: dict[str, Any]
    max_output_tokens: int = 8192
    temperature: float = 0.2
    images: tuple[ImagePart, ...] = ()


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
