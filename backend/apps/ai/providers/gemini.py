"""Google Gemini through its REST ``generateContent`` endpoint (ADR-11).

Plain HTTPS with httpx rather than an SDK, so the request is easy to read and to mock. The
API key comes only from the environment (``GEMINI_API_KEY`` in backend/.env) and is sent in
the ``x-goog-api-key`` header, never in a URL where it could end up in logs.

Data handling: on Gemini's free tier, prompts are used to improve Google's products; on the
paid tier they are not. Real customer data must only go through a paid (billing-linked) key.
"""

import base64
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

API_ROOT = "https://generativelanguage.googleapis.com/v1beta"
RETRYABLE_STATUS = {408, 429, 500, 502, 503, 504}
_BLOCKED_FINISH = {
    "SAFETY",
    "RECITATION",
    "BLOCKLIST",
    "PROHIBITED_CONTENT",
    "SPII",
    "LANGUAGE",
}


class GeminiProvider:
    name = "gemini"

    def __init__(
        self,
        *,
        api_key: str,
        model: str,
        timeout: float = 120.0,
        transport: httpx.BaseTransport | None = None,
    ):
        if not api_key:
            raise ProviderError("GEMINI_API_KEY is not set. Add it to backend/.env to use Gemini.")
        self.model = model
        self._api_key = api_key
        self._client = httpx.Client(timeout=timeout, transport=transport)

    def build_body(self, request: JsonRequest) -> dict[str, Any]:
        return {
            "systemInstruction": {"parts": [{"text": request.system}]},
            "contents": [
                {
                    "role": "user",
                    "parts": [
                        *(
                            {
                                "inlineData": {
                                    "mimeType": image.mime,
                                    "data": base64.b64encode(image.data).decode("ascii"),
                                }
                            }
                            for image in request.images
                        ),
                        {"text": request.prompt},
                    ],
                }
            ],
            "generationConfig": {
                "temperature": request.temperature,
                "maxOutputTokens": request.max_output_tokens,
                "responseMimeType": "application/json",
                "responseJsonSchema": request.schema,
            },
        }

    def generate_json(self, request: JsonRequest, *, send_schema: bool = True) -> JsonResponse:
        url = f"{API_ROOT}/models/{self.model}:generateContent"
        started = time.monotonic()
        body = self.build_body(request)
        if not send_schema:
            del body["generationConfig"]["responseJsonSchema"]
            schema = json.dumps(request.schema, ensure_ascii=False)
            body["systemInstruction"]["parts"].append(
                {"text": f"Answer with one JSON object that fits this JSON Schema:\n{schema}"}
            )
        try:
            response = self._client.post(
                url,
                json=body,
                headers={"x-goog-api-key": self._api_key, "Content-Type": "application/json"},
            )
        except httpx.TimeoutException as exc:
            raise ProviderError("Gemini took too long to answer.", retryable=True) from exc
        except httpx.HTTPError as exc:
            raise ProviderError(
                f"Couldn't reach Gemini: {type(exc).__name__}", retryable=True
            ) from exc
        latency = int((time.monotonic() - started) * 1000)

        if response.status_code == 400 and send_schema and _schema_refused(response):
            # Gemini turns down a schema it finds too large ("too many states for serving"):
            # ask with the schema written out instead. The answer is validated either way.
            return self.generate_json(request, send_schema=False)
        if response.status_code == 429:
            message = _error_message(response)
            raise RateLimited(
                f"Gemini rate limit: {message}",
                retry_after=retry_after_seconds(response.headers, _retry_delay(response) or ""),
            )
        if response.status_code != 200:
            raise ProviderError(
                f"Gemini answered HTTP {response.status_code}: {_error_message(response)}",
                retryable=response.status_code in RETRYABLE_STATUS,
            )
        try:
            body = response.json()
        except ValueError as exc:
            raise BadOutput("Gemini's reply wasn't JSON.", retryable=True) from exc

        feedback = body.get("promptFeedback") or {}
        if feedback.get("blockReason"):
            raise ProviderRefused(f"Gemini blocked the request ({feedback['blockReason']}).")
        candidates = body.get("candidates") or []
        if not candidates:
            raise BadOutput("Gemini returned no answer.", retryable=True)
        candidate = candidates[0]
        finish = candidate.get("finishReason", "")
        if finish in _BLOCKED_FINISH:
            raise ProviderRefused(f"Gemini stopped the answer ({finish}).")
        if finish == "MAX_TOKENS":
            raise Truncated("Gemini's answer was cut off (too long).")

        parts = (candidate.get("content") or {}).get("parts") or []
        # Thought summaries (if any) are flagged with "thought": true; skip them.
        text = "".join(p.get("text", "") for p in parts if not p.get("thought"))
        try:
            data = json.loads(text)
        except ValueError as exc:
            raise BadOutput("Gemini's answer wasn't valid JSON.", retryable=True) from exc

        usage = body.get("usageMetadata") or {}
        output_tokens = int(usage.get("candidatesTokenCount", 0)) + int(
            usage.get("thoughtsTokenCount", 0)
        )
        return JsonResponse(
            data=data,
            provider=self.name,
            model=body.get("modelVersion") or self.model,
            input_tokens=int(usage.get("promptTokenCount", 0)),
            output_tokens=output_tokens,
            latency_ms=latency,
        )


def _schema_refused(response: httpx.Response) -> bool:
    message = _error_message(response).casefold()
    return "schema" in message or "too many states" in message


def _error_message(response: httpx.Response) -> str:
    try:
        message = response.json().get("error", {}).get("message", "")
    except ValueError:
        message = ""
    return (message or response.reason_phrase or "error")[:300]


def _retry_delay(response: httpx.Response) -> str:
    """Gemini puts the wait in error.details[].retryDelay, such as "7s"."""
    try:
        details = response.json().get("error", {}).get("details", []) or []
    except ValueError:
        return ""
    for detail in details:
        delay = detail.get("retryDelay") if isinstance(detail, dict) else None
        if delay:
            return f"retry in {delay}"
    return ""
