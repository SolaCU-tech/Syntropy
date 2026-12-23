"""A provider that never leaves the machine: for tests, CI and the evaluation set's gold run.

Give it a function that answers each request, or a dict of canned answers by purpose. It
counts tokens roughly (4 characters per token) so cost tracking can be tested too.
"""

import json
from collections.abc import Callable
from typing import Any

from .base import JsonRequest, JsonResponse, ProviderError

Responder = Callable[[JsonRequest], Any]

DEFAULT_QA = {"verdict": "accept", "confidence": 0.95, "summary": "Looks right.", "issues": []}
# The read-only checks (ADR-34): by default the fake AI asks for none.
NO_CHECKS = {"checks": [], "done": True}
NO_EXPLANATIONS = {"explanations": []}
NO_CODES = {"codes": []}


class FakeProvider:
    name = "fake"

    def __init__(
        self,
        responder: Responder | dict[str, Any] | None = None,
        *,
        model: str = "fake-model",
    ):
        self.model = model
        self.requests: list[JsonRequest] = []
        if responder is None:
            responder = {}
        if isinstance(responder, dict):
            answers = {
                "qa": DEFAULT_QA,
                "investigate": NO_CHECKS,
                "qa_investigate": NO_CHECKS,
                "explain": NO_EXPLANATIONS,
                "codes": NO_CODES,
                **responder,
            }

            def by_purpose(request: JsonRequest) -> Any:
                if request.purpose not in answers:
                    raise ProviderError(f"FakeProvider has no answer for '{request.purpose}'")
                answer = answers[request.purpose]
                if isinstance(answer, Exception):
                    raise answer
                return answer() if callable(answer) else answer

            self._responder: Responder = by_purpose
        else:
            self._responder = responder

    def generate_json(self, request: JsonRequest) -> JsonResponse:
        self.requests.append(request)
        data = self._responder(request)
        output = json.dumps(data)
        return JsonResponse(
            data=json.loads(output),
            provider=self.name,
            model=self.model,
            input_tokens=(len(request.system) + len(request.prompt)) // 4,
            output_tokens=len(output) // 4,
        )
