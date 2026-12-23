"""The independent QA contract (spec section 7, ADR-05).

A separate call with its own instructions (and, by default, a different model) checks the
built design. It may accept, flag or reject; it never changes anything.
"""

from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, StringConstraints

Text = Annotated[str, StringConstraints(strip_whitespace=True, max_length=500)]


class QAIssue(BaseModel):
    model_config = ConfigDict(extra="ignore", frozen=True)

    severity: Literal["error", "warning", "info"]
    table: Text | None = None
    field: Text | None = None
    message: Text
    confidence: Annotated[float, Field(ge=0, le=1)] = 0.5
    # The ids of the QA's own checks on the file that show the issue (ADR-34).
    evidence: Annotated[
        list[Annotated[str, StringConstraints(max_length=20)]], Field(max_length=15)
    ] = []


class QAReport(BaseModel):
    model_config = ConfigDict(extra="ignore", frozen=True)

    verdict: Literal["accept", "flag", "reject"]
    confidence: Annotated[float, Field(ge=0, le=1)]
    summary: Text = ""
    issues: Annotated[list[QAIssue], Field(max_length=50)] = []
    # What the owner asked for in their own words that the design goes against.
    against_owner: Annotated[list[Text], Field(max_length=10)] = []


QA_JSON_SCHEMA = {
    "type": "object",
    "properties": {
        "verdict": {"type": "string", "enum": ["accept", "flag", "reject"]},
        "confidence": {"type": "number", "minimum": 0, "maximum": 1},
        "summary": {"type": "string"},
        "against_owner": {
            "type": "array",
            "items": {"type": "string"},
            "description": "Each thing <owner_words> asks for that the design does not do or "
            "goes against; [] when it follows them all.",
        },
        "issues": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "severity": {"type": "string", "enum": ["error", "warning", "info"]},
                    "table": {"type": ["string", "null"]},
                    "field": {"type": ["string", "null"]},
                    "message": {"type": "string"},
                    "confidence": {"type": "number", "minimum": 0, "maximum": 1},
                    "evidence": {
                        "type": "array",
                        "items": {"type": "string"},
                        "description": "Ids of your checks that show this issue.",
                    },
                },
                "required": ["severity", "message", "confidence"],
            },
        },
    },
    "required": ["verdict", "confidence", "summary", "against_owner", "issues"],
}
