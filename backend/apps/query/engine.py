"""Run a query: validate, compile, check its budget, execute read-only, format the result.

Spec sections 10 and 20: reads run read-only with a statement timeout, under the
``syntropy_query`` database role where it exists (SELECT on the record tables only), and a
query whose estimated cost is over budget is refused before it runs. Money and decimals come
back as strings, never floats (ADR-25).
"""

from __future__ import annotations

import json
import logging
from dataclasses import asdict, dataclass
from datetime import date, datetime
from decimal import ROUND_HALF_UP, Decimal
from typing import Any
from zoneinfo import ZoneInfo

from django.conf import settings
from django.db import DatabaseError, connection, transaction
from django.utils import timezone
from pydantic import ValidationError

from apps.storage.schema import active_schema
from apps.tenancy.models import Workspace

from .compiler import Column, Compiled, QueryError, compile_query
from .spec import QuerySpec

logger = logging.getLogger("syntropy.query")


class QueryTooExpensive(QueryError):
    pass


class QueryTimedOut(QueryError):
    pass


@dataclass
class QueryResult:
    columns: list[Column]
    rows: list[dict[str, Any]]
    truncated: bool
    query: dict[str, Any]

    def as_dict(self) -> dict[str, Any]:
        return {
            "columns": [
                {k: v for k, v in asdict(c).items() if k != "output"} for c in self.columns
            ],
            "rows": self.rows,
            "truncated": self.truncated,
            "query": self.query,
        }


def parse_spec(raw: Any) -> QuerySpec:
    try:
        return QuerySpec.model_validate(raw)
    except ValidationError as exc:
        details: dict[str, list[str]] = {}
        for err in exc.errors()[:10]:
            where = ".".join(str(p) for p in err["loc"]) or "query"
            details.setdefault(where, []).append(err["msg"].removeprefix("Value error, "))
        raise QueryError(details) from None


def workspace_today(workspace: Workspace) -> date:
    return timezone.now().astimezone(ZoneInfo(workspace.timezone)).date()


def run_query(
    workspace: Workspace,
    raw: Any,
    *,
    today: date | None = None,
    allowed_tables: frozenset[str] | None = None,
) -> QueryResult:
    """Run a query AST. ``allowed_tables`` limits it to a member's tables (None: all)."""
    spec = raw if isinstance(raw, QuerySpec) else parse_spec(raw)
    compiled = compile_query(
        active_schema(workspace),
        spec,
        workspace_id=workspace.pk,
        timezone=workspace.timezone,
        today=today or workspace_today(workspace),
        allowed_tables=allowed_tables,
    )
    rows = execute(compiled)
    truncated = len(rows) > compiled.limit
    return QueryResult(
        columns=compiled.columns,
        rows=[_format(compiled.columns, r) for r in rows[: compiled.limit]],
        truncated=truncated,
        query=spec.model_dump(mode="json", exclude_defaults=True),
    )


def execute(compiled: Compiled) -> list[dict[str, Any]]:
    """Run read-only inside a savepoint that is always rolled back, so the SET LOCALs (role,
    read-only, timeout) end with it, even inside a longer request transaction."""
    rows: list[dict[str, Any]] = []
    try:
        with transaction.atomic():
            with connection.cursor() as cursor:
                role = query_role()
                if role:
                    cursor.execute(f'SET LOCAL ROLE "{role}"')
                cursor.execute("SET LOCAL transaction_read_only = on")
                cursor.execute(
                    "SELECT set_config('statement_timeout', %s, true)",
                    [str(int(settings.QUERY_TIMEOUT_MS))],
                )
                cursor.execute("EXPLAIN (FORMAT JSON) " + compiled.sql, compiled.params)
                plan = cursor.fetchone()[0]
                plan = json.loads(plan) if isinstance(plan, str) else plan
                cost = float(plan[0]["Plan"]["Total Cost"])
                if cost > settings.QUERY_MAX_COST:
                    logger.warning("Query refused over budget", extra={"query_cost": cost})
                    raise QueryTooExpensive(
                        {
                            "query": [
                                "This question would take too long to answer. Narrow it "
                                "down, for example to a shorter period."
                            ]
                        }
                    )
                cursor.execute(compiled.sql, compiled.params)
                names = [c.name for c in cursor.description]
                rows = [dict(zip(names, r, strict=True)) for r in cursor.fetchall()]
            transaction.set_rollback(True)
    except DatabaseError as exc:
        if "statement timeout" in str(exc):
            raise QueryTimedOut(
                {"query": ["This question took too long to answer. Try a narrower one."]}
            ) from None
        raise
    return rows


_role_checked: dict[str, bool] = {}


def query_role() -> str | None:
    """The read-only role to switch to, if the database has it and we may use it."""
    role = settings.QUERY_DB_ROLE
    if not role:
        return None
    if role not in _role_checked:
        with connection.cursor() as cursor:
            cursor.execute(
                "SELECT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = %s) "
                "AND pg_has_role(current_user, %s, 'MEMBER')",
                [role, role],
            )
            _role_checked[role] = bool(cursor.fetchone()[0])
        if not _role_checked[role]:
            logger.warning("Query role %s isn't available; using read-only mode only", role)
    return role if _role_checked[role] else None


def _format(columns: list[Column], row: dict[str, Any]) -> dict[str, Any]:
    out: dict[str, Any] = {}
    if "id" in row:
        out["id"] = str(row["id"])
    for c in columns:
        value = row.get(c.key)
        if c.type == "reference":
            out[c.key] = {"id": str(value), "title": row.get(f"{c.key}_title")} if value else None
            continue
        out[c.key] = _scalar(c, value)
    return out


def _scalar(c: Column, value: Any) -> Any:
    if value is None:
        return None
    if isinstance(value, Decimal):
        if c.type == "count":
            return int(value)
        if c.agg == "avg":
            places = c.scale if c.scale is not None else 2
            return format(value.quantize(Decimal(1).scaleb(-places), ROUND_HALF_UP), "f")
        if c.type == "integer":
            return int(value)
        if c.scale is not None:
            return format(value.quantize(Decimal(1).scaleb(-c.scale)), "f")
        return format(value, "f")
    if isinstance(value, datetime):
        return value.astimezone(ZoneInfo("UTC")).isoformat().replace("+00:00", "Z")
    if isinstance(value, date):
        return value.isoformat()
    return value
