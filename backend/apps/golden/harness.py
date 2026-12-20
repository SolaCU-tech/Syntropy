"""Run a golden case through the whole pipeline and compare it with the expected answers.

One run is what an owner does: sign up, describe the business, upload the files, let the AI
design the workspace, answer the review, activate, then ask questions and open the starter
reports. The AI's answers are replayed from the case's recordings (``proposal.json``, and
each Ask question's recorded query), so the run is deterministic and free; ``live=True``
asks the configured provider instead and scores what it says against the same answers.

Everything is checked against ``expected.json``, written from the spreadsheet itself (see
``apps.golden.build``), never from Syntropy's own output. A run returns every difference it
finds rather than stopping at the first, so one CI run shows the whole picture.
"""

from __future__ import annotations

import json
import re
import time
from contextlib import ExitStack
from dataclasses import dataclass, field, replace
from datetime import date
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Any
from unittest import mock

from django.conf import settings
from django.contrib.auth import get_user_model
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import override_settings
from rest_framework.test import APIClient

from apps.ai.providers import FakeProvider, override_provider

CASES_DIR = Path(__file__).resolve().parent / "cases"
# Held-out cases (ADR-34): never used to tune prompts or code, not run in CI. They are
# scored with ``run_golden --holdout`` at the end of each phase.
HOLDOUT_DIR = Path(__file__).resolve().parent / "holdout"

DEFAULT_QA = {"verdict": "accept", "confidence": 0.95, "summary": "Looks right.", "issues": []}

# Review items that are never questions about the owner's data being wrong.
INFO_KINDS = {"ai_assumption"}


@dataclass
class Case:
    slug: str
    dir: Path
    title: str
    business: dict[str, Any]
    files: list[str]
    today: date
    proposal: dict[str, Any]
    expected: dict[str, Any]
    qa: dict[str, Any] = field(default_factory=lambda: dict(DEFAULT_QA))
    # The AI's read-only checks (ADR-34), replayed round by round: the designer's
    # (``investigate.json``) and the QA's (``qa_checks.json``). None: it asked for none.
    investigate: list[dict[str, Any]] = field(default_factory=list)
    qa_checks: list[dict[str, Any]] = field(default_factory=list)
    # The AI's explanations of rows a rule doesn't fit (ADR-34 phase 6, ``explain.json``).
    explain: dict[str, Any] = field(default_factory=lambda: {"explanations": []})
    # The design expected.json was written against, when the run replays another one
    # (``with_design``). None: ``proposal`` is that design.
    reference: dict[str, Any] | None = None
    # The queries a live Ask built, by question, written with labels (``ask.json``):
    # replayed instead of the expected queries when present.
    ask: dict[str, Any] | None = None

    def file_bytes(self) -> dict[str, bytes]:
        return {name: (self.dir / "files" / name).read_bytes() for name in self.files}


def load_case(slug: str, *, holdout: bool = False) -> Case:
    path = (HOLDOUT_DIR if holdout else CASES_DIR) / slug
    meta = json.loads((path / "case.json").read_text(encoding="utf-8"))
    qa_path = path / "qa.json"
    return Case(
        slug=slug,
        dir=path,
        title=meta.get("title") or slug,
        business=meta["business"],
        files=meta["files"],
        today=date.fromisoformat(meta["today"]),
        proposal=json.loads((path / "proposal.json").read_text(encoding="utf-8")),
        expected=json.loads((path / "expected.json").read_text(encoding="utf-8")),
        qa=json.loads(qa_path.read_text(encoding="utf-8")) if qa_path.exists() else DEFAULT_QA,
        investigate=_optional(path / "investigate.json"),
        qa_checks=_optional(path / "qa_checks.json"),
        explain=_optional(path / "explain.json") or {"explanations": []},
    )


def with_design(case: Case, folder: Path) -> Case:
    """The case replaying another design: the AI's answers saved by ``run_golden --live
    --save-design`` (folder/proposal.json, and investigate, qa_checks, explain when there).
    The expected answers stay, matched to that design by sheet and column."""
    return replace(
        case,
        reference=case.reference or case.proposal,
        proposal=json.loads((folder / "proposal.json").read_text(encoding="utf-8")),
        investigate=_optional(folder / "investigate.json"),
        qa_checks=_optional(folder / "qa_checks.json"),
        explain=_optional(folder / "explain.json") or {"explanations": []},
        ask=_optional(folder / "ask.json") or None,
    )


def _optional(path: Path) -> list[dict[str, Any]]:
    return json.loads(path.read_text(encoding="utf-8")) if path.exists() else []


def _rounds(recorded: list[dict[str, Any]]):
    """Answer each check request with the next recorded round, then with "done"."""
    answers = iter(recorded)
    return lambda: next(answers, {"checks": [], "done": True})


def case_slugs(*, holdout: bool = False) -> list[str]:
    folder = HOLDOUT_DIR if holdout else CASES_DIR
    return sorted(p.parent.name for p in folder.glob("*/case.json"))


# --- The result ----------------------------------------------------------------------------


@dataclass
class Result:
    slug: str
    problems: list[str] = field(default_factory=list)
    checks: int = 0
    notes: list[str] = field(default_factory=list)
    # What the AI said in a live run, so it can be saved as the new recording.
    recorded: dict[str, Any] = field(default_factory=dict)
    # The scorecard (ADR-34): how many questions the owner was asked, and how many values
    # came out wrong without a question about them. See ``apps.golden.scorecard``.
    score: dict[str, Any] = field(default_factory=dict)
    # Fields the review asked about, and wrong values per field: (table, field) labels.
    asked: set[tuple[str, str]] = field(default_factory=set)
    wrong_values: dict[tuple[str, str], int] = field(default_factory=dict)

    def check(self, ok: bool, problem: str) -> bool:
        self.checks += 1
        if not ok:
            self.problems.append(problem)
        return ok

    def summary(self, limit: int = 400) -> str:
        lines = [f"{self.slug}: {len(self.problems)} problems in {self.checks} checks"]
        lines += [f"  (known gap) {n}" for n in self.notes]
        lines += [f"  - {p}" for p in self.problems[:limit]]
        if len(self.problems) > limit:
            lines.append(f"  ... and {len(self.problems) - limit} more")
        return "\n".join(lines)


# --- Comparing values ----------------------------------------------------------------------


def _decimal(value: Any) -> Decimal | None:
    if value is None or value == "" or isinstance(value, bool):
        return None
    try:
        return Decimal(str(value))
    except InvalidOperation:
        return None


def _text(value: Any) -> str:
    return re.sub(r"\s+", " ", str(value)).strip().casefold()


def same_value(kind: str, expected: Any, actual: Any, *, scale: int | None = None) -> bool:
    """Is a stored value the spreadsheet's value? ``kind`` is the field's SSD type."""
    if expected in (None, ""):
        return actual in (None, "")
    if actual in (None, ""):
        return False
    if kind in ("integer", "decimal"):
        e, a = _decimal(expected), _decimal(actual)
        if e is None or a is None:
            return False
        # A value is stored at the field's scale: compare at that scale, rounding half up.
        places = Decimal(1).scaleb(-(scale if scale is not None else 4))
        return abs(e - a) <= places / 2 + Decimal("1e-9")
    if kind == "date":
        return str(expected)[:10] == str(actual)[:10]
    if kind == "boolean":
        truthy = {"true", "yes", "1", "y"}
        return (_text(expected) in truthy) == (actual is True or _text(actual) in truthy)
    return _text(expected) == _text(actual)


# --- Running the pipeline ------------------------------------------------------------------


class Run:
    """The owner's journey for one case, against the test database."""

    def __init__(self, case: Case, *, live: bool = False):
        self.case = case
        self.live = live
        self.result = Result(case.slug)
        user_model = get_user_model()
        self.user = user_model.objects.create_user(
            username=f"golden-{case.slug}"[:150],
            email=f"golden-{case.slug}@example.com",
            password=None,
        )
        self.client = APIClient()
        self.client.force_authenticate(self.user)
        self.ws: str = ""

    def api(self, method: str, path: str, data: Any = None, status: int = 200, **kw) -> Any:
        response = getattr(self.client, method)(
            f"/api/workspaces/{self.ws}/{path}", data, format=kw.pop("format", "json"), **kw
        )
        if response.status_code != status:
            raise AssertionError(
                f"{method.upper()} {path} answered {response.status_code}: "
                f"{getattr(response, 'data', response.content)!r}"[:2000]
            )
        return response.data

    # The journey

    def onboard(self) -> None:
        b = self.case.business
        response = self.client.post(
            "/api/onboarding/",
            {
                "business_name": b["name"],
                "business_type": b.get("business_type", "other"),
                "size": "2_5",
            },
            format="json",
        )
        if response.status_code != 201:
            raise AssertionError(f"Onboarding answered {response.status_code}: {response.data!r}")
        self.ws = response.data["workspace"]["id"]
        self.api(
            "patch",
            "onboarding/",
            {
                "description": b.get("description", ""),
                "quick_facts": b.get("quick_facts", []),
                "step": "records",
                "no_files": not self.case.files,
                "consent": True,
            },
        )
        for name, data in self.case.file_bytes().items():
            self.api(
                "post",
                "source-files/",
                {"file": SimpleUploadedFile(name, data)},
                status=201,
                format="multipart",
            )

    def generate(self) -> dict[str, Any]:
        started = time.monotonic()
        with ExitStack() as stack:
            if not self.live:
                stack.enter_context(
                    override_provider(
                        FakeProvider(
                            {
                                "proposal": self.case.proposal,
                                "qa": self.case.qa,
                                "investigate": _rounds(self.case.investigate),
                                "qa_investigate": _rounds(self.case.qa_checks),
                                "explain": self.case.explain,
                            }
                        )
                    )
                )
            self.api("post", "generation-jobs/", {}, status=201)
        self.result.score["design_seconds"] = round(time.monotonic() - started, 1)
        job = self.api("get", "generation-jobs/")
        if self.live:
            from apps.ingestion.models import GenerationJob

            latest = GenerationJob.objects.filter(workspace_id=self.ws).latest("created_at")
            proposal = dict(latest.proposal or {})
            investigation = proposal.pop("investigation", [])
            explained = proposal.pop("explanations", [])
            KEPT = ("id", "formula", "reason")  # noqa: N806
            self.result.recorded["explain"] = (
                {"explanations": [{k: e[k] for k in KEPT} for e in explained]} if explained else []
            )
            self.result.recorded["proposal"] = proposal
            self.result.recorded["investigate"] = [{"checks": r["checks"]} for r in investigation]
            qa_checks = (latest.qa_report or {}).get("checks") or []
            keys = ("answer",)
            self.result.recorded["qa_checks"] = (
                [{"checks": [{k: v for k, v in c.items() if k not in keys} for c in qa_checks]}]
                if qa_checks
                else []
            )
        return job


def journey(case: Case, *, live: bool = False) -> Result:
    """Run one case end to end and check everything. Call inside a database transaction
    that is rolled back afterwards (pytest's django_db, or ``run_golden``)."""
    from . import checks

    with ExitStack() as stack:
        # Jobs and emails queued "on commit" run at once: the transaction never commits.
        stack.enter_context(
            mock.patch(
                "django.db.transaction.on_commit",
                lambda fn, using=None, robust=False: fn(),
            )
        )
        # The API is called in-process, as Django's test client ("testserver"), also when
        # ``run_golden`` runs outside the test runner.
        hosts = [*settings.ALLOWED_HOSTS, "testserver"]
        # Emails stay in memory: a case's made-up addresses must never reach a real email
        # service (Resend refuses example.com), also on a live run.
        stack.enter_context(
            override_settings(
                CELERY_TASK_ALWAYS_EAGER=True,
                ALLOWED_HOSTS=hosts,
                EMAIL_BACKEND="django.core.mail.backends.locmem.EmailBackend",
            )
        )
        run = Run(case, live=live)
        run.onboard()
        try:
            checks.run_checks(run)
        except Exception as exc:  # noqa: BLE001 - keep what the AI answered for a look
            if not live:
                raise
            # A live run that stops still returns its result, so --save-design writes the
            # design that stopped it.
            run.result.check(False, f"Stopped: {exc}"[:2000])
            return run.result
        from .scorecard import finish_score, over_baseline

        finish_score(run)
        problem = over_baseline(run.result)
        run.result.check(problem is None, problem or "")
        return run.result
