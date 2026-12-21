"""Groq through its OpenAI-compatible chat completions endpoint, for testing (ADR-11 note).

Gemini stays the agreed provider for the early MVP; Groq is a second implementation of the
same interface so the evaluation set and the app can be tried without Gemini billing.

Structured output uses ``response_format`` with ``type: json_schema`` in best-effort mode
(``strict: false``): Groq's strict mode needs every property required, and Syntropy's
proposal schema has optional properties. The answer is validated with Pydantic anyway, and a
reply Groq itself rejects as not matching the schema counts as bad output and is retried.

The key comes only from ``GROQ_API_KEY`` in backend/.env and is sent in the Authorization
header. Data handling (checked 7 Dec 2026, console.groq.com/docs/your-data): Groq keeps
inference requests for up to 30 days for reliability and abuse monitoring unless Zero Data
Retention is switched on in Data Controls, and stores data in the United States. Switch ZDR
on before any real customer data goes through it.
"""

import json
import time
from typing import Any

import httpx

from .base import (
    BadOutput,
    JsonRequest,
    JsonResponse,
    ProviderError,
    ProviderRefused,
    RateLimited,
    Truncated,
    retry_after_seconds,
)

API_URL = "https://api.groq.com/openai/v1/chat/completions"
RETRYABLE_STATUS = {408, 429, 500, 502, 503, 504}


class GroqProvider:
    name = "groq"

    def __init__(
        self,
        *,
        api_key: str,
        model: str,
        reasoning_effort: str = "",
        timeout: float = 120.0,
        transport: httpx.BaseTransport | None = None,
    ):
        if not api_key:
            raise ProviderError("GROQ_API_KEY is not set. Add it to backend/.env to use Groq.")
        self.model = model
        self._api_key = api_key
        self._reasoning_effort = reasoning_effort
        self._client = httpx.Client(timeout=timeout, transport=transport)

    def build_body(self, request: JsonRequest) -> dict[str, Any]:
        body: dict[str, Any] = {
            "model": self.model,
            "messages": [
                {"role": "system", "content": request.system},
                {"role": "user", "content": request.prompt},
            ],
            "temperature": request.temperature,
            "max_completion_tokens": request.max_output_tokens,
            "response_format": {
                "type": "json_schema",
                "json_schema": {"name": request.purpose, "strict": False, "schema": request.schema},
            },
        }
        # Only reasoning models (gpt-oss) take this; other models reject it with a 400.
        if self._reasoning_effort and "gpt-oss" in self.model:
            body["reasoning_effort"] = self._reasoning_effort
        return body

    def generate_json(self, request: JsonRequest) -> JsonResponse:
        if request.images:
            raise ProviderError("The Groq test provider can't read pictures; use Gemini.")
        started = time.monotonic()
        try:
            response = self._client.post(
                API_URL,
                json=self.build_body(request),
                headers={
                    "Authorization": f"Bearer {self._api_key}",
                    "Content-Type": "application/json",
                },
            )
        except httpx.TimeoutException as exc:
            raise ProviderError("Groq took too long to answer.", retryable=True) from exc
        except httpx.HTTPError as exc:
            raise ProviderError(
                f"Couldn't reach Groq: {type(exc).__name__}", retryable=True
            ) from exc
        latency = int((time.monotonic() - started) * 1000)

        if response.status_code != 200:
            code, message = _error(response)
            if response.status_code == 429:
                raise RateLimited(
                    f"Groq rate limit: {message}",
                    retry_after=retry_after_seconds(response.headers, message),
                )
            if response.status_code == 400 and (
                code == "json_validate_failed" or "schema" in message.lower()
            ):
                # Best-effort structured output that didn't match: ask again.
                raise BadOutput(f"Groq's answer didn't match the schema: {message}", retryable=True)
            raise ProviderError(
                f"Groq answered HTTP {response.status_code}: {message}",
                retryable=response.status_code in RETRYABLE_STATUS,
            )
        try:
            body = response.json()
        except ValueError as exc:
            raise BadOutput("Groq's reply wasn't JSON.", retryable=True) from exc

        choices = body.get("choices") or []
        if not choices:
            raise BadOutput("Groq returned no answer.", retryable=True)
        choice = choices[0]
        finish = choice.get("finish_reason", "")
        if finish == "content_filter":
            raise ProviderRefused("Groq stopped the answer (content filter).")
        if finish == "length":
            raise Truncated("Groq's answer was cut off (too long).")
        message = choice.get("message") or {}
        if message.get("refusal"):
            raise ProviderRefused(f"Groq refused: {str(message['refusal'])[:200]}")
        try:
            data = json.loads(message.get("content") or "")
        except ValueError as exc:
            raise BadOutput("Groq's answer wasn't valid JSON.", retryable=True) from exc

        usage = body.get("usage") or {}
        return JsonResponse(
            data=data,
            provider=self.name,
            model=body.get("model") or self.model,
            input_tokens=int(usage.get("prompt_tokens", 0)),
            output_tokens=int(usage.get("completion_tokens", 0)),
            latency_ms=latency,
        )


def _error(response: httpx.Response) -> tuple[str, str]:
    try:
        error = response.json().get("error", {}) or {}
    except ValueError:
        error = {}
    message = error.get("message", "") or response.reason_phrase or "error"
    return str(error.get("code", "") or ""), str(message)[:300]
