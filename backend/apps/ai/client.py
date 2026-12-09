"""One guarded way to ask a model for structured JSON (spec sections 7 and 20).

``ask_json`` checks the workspace's AI budget, calls the configured provider, retries
transient failures, validates the answer against a Pydantic contract, and records tokens and
cost. Model output is never trusted: if it doesn't validate after one retry, the caller gets
``BadOutput`` and the pipeline abstains instead of guessing.
"""

import logging
import time
from dataclasses import dataclass, replace
from decimal import Decimal

from django.conf import settings
from django.db.models import Sum
from pydantic import BaseModel, ValidationError

from .pricing import cost_usd
from .providers import (
    BadOutput,
    JsonRequest,
    ProviderError,
    RateLimited,
    Truncated,
    get_provider,
)

logger = logging.getLogger("syntropy.ai")

MAX_ATTEMPTS = 3
# A cut-off answer is retried with twice the output room, up to this (Gemini Flash allows 65,536).
MAX_OUTPUT_TOKENS_CEILING = 65_536
# Rate limits (HTTP 429) get extra attempts on top, each waiting as long as the provider asks.
RATE_LIMIT_RETRIES = 4


class BudgetExceeded(ProviderError):
    code = "budget_exceeded"


@dataclass
class UsageSink:
    """Where usage is recorded. The pipeline writes AIUsage rows; the eval set keeps totals."""

    workspace: object | None = None
    job: object | None = None
    input_tokens: int = 0
    output_tokens: int = 0
    cost: Decimal = Decimal(0)
    calls: int = 0
    retries: int = 0
    ai_ms: int = 0  # time spent waiting for the provider's answers
    waited_seconds: float = 0.0  # time spent sleeping between retries

    def wait(self, seconds: float) -> None:
        """Sleep before a retry, and count it."""
        seconds = max(0.0, seconds * settings.AI_RETRY_DELAY_FACTOR)
        self.retries += 1
        self.waited_seconds += seconds
        if seconds:
            time.sleep(seconds)

    def record(
        self,
        *,
        purpose: str,
        provider: str,
        model: str,
        input_tokens: int,
        output_tokens: int,
        latency_ms: int,
        error_code: str = "",
    ) -> Decimal:
        cost = cost_usd(model, input_tokens, output_tokens)
        self.input_tokens += input_tokens
        self.output_tokens += output_tokens
        self.cost += cost
        self.calls += 1
        self.ai_ms += latency_ms
        if self.workspace is not None:
            from .models import AIUsage

            AIUsage.objects.create(
                workspace=self.workspace,
                job=self.job,
                purpose=purpose,
                provider=provider,
                model=model[:100],
                input_tokens=input_tokens,
                output_tokens=output_tokens,
                cost_usd=cost,
                latency_ms=latency_ms,
                succeeded=not error_code,
                error_code=error_code,
            )
        return cost


def workspace_spend(workspace) -> Decimal:
    from .models import AIUsage

    total = AIUsage.objects.filter(workspace=workspace).aggregate(s=Sum("cost_usd"))["s"]
    return total or Decimal(0)


def check_budget(workspace) -> None:
    budget = Decimal(str(settings.AI_WORKSPACE_BUDGET_USD))
    if workspace is not None and workspace_spend(workspace) >= budget:
        raise BudgetExceeded(
            f"This workspace has used its AI budget (${budget}). Raise "
            "AI_WORKSPACE_BUDGET_USD to continue."
        )


def ask_json[T: BaseModel](request: JsonRequest, contract: type[T], sink: UsageSink) -> T:
    """Ask for JSON matching ``contract``; return the validated object."""
    provider = get_provider(request.purpose)
    last_error: ProviderError | None = None
    attempt = rate_limited = 0
    while attempt < MAX_ATTEMPTS:
        attempt += 1
        check_budget(sink.workspace)
        try:
            response = provider.generate_json(request)
        except ProviderError as exc:
            sink.record(
                purpose=request.purpose,
                provider=provider.name,
                model=provider.model,
                input_tokens=0,
                output_tokens=0,
                latency_ms=0,
                error_code=exc.code,
            )
            last_error = exc
            logger.warning(
                "AI call failed",
                extra={
                    "purpose": request.purpose,
                    "attempt": attempt,
                    "error_code": exc.code,
                    # The provider's own words ("HTTP 503: The model is overloaded"); they
                    # never include the API key.
                    "error": str(exc)[:300],
                },
            )
            if isinstance(exc, RateLimited) and rate_limited < RATE_LIMIT_RETRIES:
                # A rate limit isn't a failed answer: wait as asked and don't use up an attempt.
                rate_limited += 1
                attempt -= 1
                # Gemini usually says how long; without a hint, back off 2, 4, 8, 16 seconds.
                wait = exc.retry_after + 0.5 if exc.retry_after is not None else 2**rate_limited
                sink.wait(min(wait, settings.AI_MAX_RETRY_WAIT_SECONDS))
                continue
            if (
                isinstance(exc, Truncated)
                and attempt < MAX_ATTEMPTS
                and request.max_output_tokens < MAX_OUTPUT_TOKENS_CEILING
            ):
                # Cut off: ask again with more room for the answer (and the model's thinking).
                request = replace(
                    request,
                    max_output_tokens=min(request.max_output_tokens * 2, MAX_OUTPUT_TOKENS_CEILING),
                )
                continue
            if not exc.retryable or attempt == MAX_ATTEMPTS:
                raise
            # Timeouts and server errors: a short pause (1 then 2 seconds), or what was asked.
            wait = max(2 ** (attempt - 1), exc.retry_after or 0)
            sink.wait(min(wait, settings.AI_MAX_RETRY_WAIT_SECONDS))
            continue

        try:
            result = contract.model_validate(response.data)
        except ValidationError as exc:
            sink.record(
                purpose=request.purpose,
                provider=response.provider,
                model=response.model,
                input_tokens=response.input_tokens,
                output_tokens=response.output_tokens,
                latency_ms=response.latency_ms,
                error_code="bad_output",
            )
            last_error = BadOutput(
                f"The answer didn't match the expected shape: {exc.error_count()} problem(s)",
                retryable=True,
            )
            logger.warning(
                "AI answer failed validation",
                extra={"purpose": request.purpose, "attempt": attempt},
            )
            if attempt == MAX_ATTEMPTS:
                raise last_error from exc
            continue

        sink.record(
            purpose=request.purpose,
            provider=response.provider,
            model=response.model,
            input_tokens=response.input_tokens,
            output_tokens=response.output_tokens,
            latency_ms=response.latency_ms,
        )
        return result
    raise last_error or ProviderError("The AI call failed.")
