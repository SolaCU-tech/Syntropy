"""Optional AI phrasing of an insight (spec sections 7 and 10, ADR-23).

The model never sees record values or numbers: it gets the template sentence with
{placeholders} and says what kind of value each one holds. Its sentence is accepted only if
it keeps every placeholder exactly once and adds no digits of its own; otherwise the
template is used. Off unless INSIGHT_PHRASING is on.
"""

from __future__ import annotations

import json
import logging
import re

from django.conf import settings
from pydantic import BaseModel, Field

from apps.ai.client import UsageSink, ask_json
from apps.ai.providers import JsonRequest, ProviderError

from .detectors import Finding

logger = logging.getLogger("syntropy.insights")

PLACEHOLDER = re.compile(r"\{(\w+)\}")
KINDS = {
    "money": "an amount of money",
    "count": "a whole number",
    "percent": "a percentage",
    "days": "a number of days",
    "quantity": "a quantity",
}
SYSTEM = (
    "You rewrite one short business insight for a small-business owner in plain, friendly "
    "English. Keep every {placeholder} exactly as written, each exactly once. Do not write "
    "any digits, amounts, dates or names yourself. One sentence or two, at most 40 words."
)


class Phrasing(BaseModel):
    sentence: str = Field(max_length=400)


def acceptable(phrased: str, template: str) -> bool:
    wanted = PLACEHOLDER.findall(template)
    got = PLACEHOLDER.findall(phrased)
    if sorted(got) != sorted(wanted) or len(set(got)) != len(got):
        return False
    return not re.search(r"\d", PLACEHOLDER.sub("", phrased))


def phrase(workspace, finding: Finding) -> tuple[str, bool]:
    """The sentence to show, and whether the model's phrasing was used."""
    fallback = finding.sentence()
    if finding.by_ai:
        return fallback, True
    if not settings.INSIGHT_PHRASING:
        return fallback, False
    slots = {k: KINDS.get(v["type"], "a number") for k, v in finding.numbers.items()}
    slots |= {k: "a name" for k in finding.names}
    request = JsonRequest(
        purpose="insight_phrasing",
        system=SYSTEM,
        prompt=json.dumps({"sentence": finding.template, "placeholders": slots}),
        schema=Phrasing.model_json_schema(),
        max_output_tokens=300,
        temperature=0.4,
    )
    try:
        answer = ask_json(request, Phrasing, UsageSink(workspace=workspace))
    except ProviderError as exc:
        logger.info("Insight phrasing skipped", extra={"error_code": exc.code})
        return fallback, False
    if not acceptable(answer.sentence, finding.template):
        logger.info("Insight phrasing rejected by the number check")
        return fallback, False
    return answer.sentence.format(**finding.values), True
