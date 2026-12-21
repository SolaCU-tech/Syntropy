"""Export a table to CSV, and a report to CSV or PDF (FR-19, spec sections 5 and 19).

Only owners and admins export (spec section 5, "Export CSV/PDF"). Every export is logged in
Activity with what was exported, never the values themselves.
"""

from __future__ import annotations

from typing import Any

from django.http import HttpResponse, StreamingHttpResponse
from django.utils.text import slugify
from drf_spectacular.types import OpenApiTypes
from drf_spectacular.utils import OpenApiParameter, OpenApiResponse, extend_schema
from rest_framework import status
from rest_framework.request import Request
from rest_framework.response import Response
from rest_framework.throttling import ScopedRateThrottle

from apps.audit.log import record
from apps.core.exceptions import ErrorSerializer
from apps.query.compiler import QueryError
from apps.query.engine import workspace_today
from apps.reports.serializers import RunRequestSerializer
from apps.reports.services import run_report
from apps.reports.views import _Base as _ReportBase
from apps.reports.views import _invalid, _no_schema
from apps.storage import flags
from apps.storage.errors import StorageError
from apps.storage.filters import apply_filters, apply_ordering, apply_search, parse_filter_param
from apps.storage.schema import active_schema
from apps.storage.views import _RecordView
from apps.tenancy.permissions import Action

from .cells import result_cell
from .pdf import report_pdf
from .tables import TooManyRows, record_ids, rows_csv, table_csv

_ERROR = OpenApiResponse(ErrorSerializer)
CSV = "text/csv; charset=utf-8"
NUMBERS = ("money", "count", "integer", "decimal", "percent")


def _attachment(response: HttpResponse, name: str) -> HttpResponse:
    response["Content-Disposition"] = f'attachment; filename="{name}"'
    response["Cache-Control"] = "no-store"
    return response


class TableExportView(_RecordView):
    """A table's records as CSV, filtered, searched and sorted like the table screen."""

    _actions = {"GET": Action.EXPORT}
    throttle_classes = [ScopedRateThrottle]
    throttle_scope = "query"

    @extend_schema(
        operation_id="tables_export",
        parameters=[
            OpenApiParameter("filter", str, description="The same filter as the record list."),
            OpenApiParameter("search", str, description="Text to find in the text fields."),
            OpenApiParameter("ordering", str, description="As in the record list."),
            OpenApiParameter("needs_check", bool, description="Only records flagged Needs check."),
        ],
        responses={(200, "text/csv"): OpenApiTypes.BINARY, 400: _ERROR, 404: _ERROR},
    )
    def get(self, request: Request, workspace_id: str, table_id: str):
        store = self.store
        table = store.schema.table(table_id)
        qs = store.queryset(table_id)
        qs = apply_filters(
            store.schema, table, qs, parse_filter_param(request.query_params.get("filter"))
        )
        qs = apply_search(table, qs, request.query_params.get("search"))
        qs = apply_ordering(table, qs, request.query_params.get("ordering"), store.schema)
        if request.query_params.get("needs_check") in ("true", "1"):
            qs = flags.only_flagged(store.workspace, qs)
        try:
            ids = record_ids(qs)
        except TooManyRows as exc:
            return Response(
                {
                    "code": "too_many_rows",
                    "message": (
                        f"This would export {exc.count:,} records; the most at once is "
                        f"{exc.limit:,}. Filter the table first."
                    ),
                },
                status=status.HTTP_400_BAD_REQUEST,
            )
        filtered = any(request.query_params.get(k) for k in ("filter", "search", "needs_check"))
        record(
            store.workspace,
            "exported",
            f"Exported {len(ids):,} {table.label} records to CSV"
            + (" (filtered)" if filtered else ""),
            actor=request.user,
            table_id=table.id,
            data={"format": "csv", "rows": len(ids), "filtered": filtered},
        )
        today = workspace_today(store.workspace).isoformat()
        response = StreamingHttpResponse(table_csv(store, table, ids), content_type=CSV)
        return _attachment(response, f"{slugify(table.label) or 'table'}-{today}.csv")


class ReportExportView(_ReportBase):
    """A report for a period as CSV (its rows) or PDF (totals, chart and rows)."""

    _actions = {"GET": Action.EXPORT}
    throttle_classes = [ScopedRateThrottle]
    throttle_scope = "query"

    @extend_schema(
        operation_id="reports_export",
        parameters=[
            OpenApiParameter("kind", str, OpenApiParameter.PATH, enum=["csv", "pdf"]),
            OpenApiParameter("period", str, description="As for running the report."),
            OpenApiParameter("start", OpenApiTypes.DATE, description="For period=custom."),
            OpenApiParameter("end", OpenApiTypes.DATE, description="For period=custom."),
        ],
        responses={
            (200, "text/csv"): OpenApiTypes.BINARY,
            (200, "application/pdf"): OpenApiTypes.BINARY,
            400: _ERROR,
            404: _ERROR,
        },
    )
    def get(self, request: Request, workspace_id: str, report_id, kind: str):
        if kind not in ("csv", "pdf"):
            return Response(
                {"code": "not_found", "message": "Reports export to CSV or PDF."},
                status=status.HTTP_404_NOT_FOUND,
            )
        report = self.report(report_id)
        args = RunRequestSerializer(data=request.query_params)
        args.is_valid(raise_exception=True)
        workspace = report.workspace
        try:
            run = run_report(
                report,
                period=args.validated_data.get("period"),
                start=args.validated_data.get("start"),
                end=args.validated_data.get("end"),
                allowed_tables=self.workspace_context.allowed_tables,
            )
        except QueryError as exc:
            return _invalid(exc)
        except StorageError as exc:
            return _no_schema(exc)

        result = run.result.as_dict()
        columns = result["columns"]
        fields = _fields(workspace, columns)
        tz = workspace.timezone
        pretty = kind == "pdf"

        def cells(row: dict[str, Any]) -> list[str]:
            return [
                result_cell(c, row.get(c["key"]), tz=tz, field=fields[i], pretty=pretty)
                for i, c in enumerate(columns)
            ]

        period = run.period.as_dict() if report.date_field else None
        stamp = f"{period['start']}-to-{period['end']}" if period and period["start"] else "all"
        name = f"{slugify(report.title) or 'report'}-{stamp}.{kind}"
        record(
            workspace,
            "exported",
            f"Exported the report {report.title} to {kind.upper()}",
            actor=request.user,
            table_id=str((report.query or {}).get("table") or ""),
            data={"format": kind, "report_id": str(report.id), "rows": len(result["rows"])},
        )
        if kind == "csv":
            body = rows_csv(columns, (cells(r) for r in result["rows"]))
            return _attachment(HttpResponse(body, content_type=CSV), name)

        content = report_pdf(
            workspace_name=workspace.name,
            title=report.title,
            description=report.description,
            period=period,
            made_on=workspace_today(workspace),
            columns=columns,
            rows=[cells(r) for r in result["rows"]],
            raw_rows=result["rows"],
            totals=_totals(run, workspace),
            chart=report.chart,
            truncated=result["truncated"],
        )
        return _attachment(HttpResponse(content, content_type="application/pdf"), name)


def _fields(workspace, columns: list[dict[str, Any]]) -> list:
    ssd = active_schema(workspace).ssd
    out = []
    for c in columns:
        table = ssd.table_by_id(c.get("table_id")) if c.get("table_id") else None
        out.append(table.field_by_id(c["field_id"]) if table and c.get("field_id") else None)
    return out


def _totals(run, workspace) -> list[tuple[str, str]]:
    """The KPI row: the report's totals, or its single row of numbers when it isn't grouped."""
    source = run.totals or (
        run.result if len(run.result.rows) == 1 and run.result.columns else None
    )
    if source is None:
        return []
    row = source.rows[0] if source.rows else {}
    out = []
    for c in source.as_dict()["columns"]:
        if c.get("role") == "dimension" or c.get("type") not in NUMBERS:
            continue
        if c.get("role") == "field" and not c.get("agg"):
            continue
        raw = row.get(c["key"])
        if raw is None:  # nothing in the period adds up to nothing
            raw = "0" if c.get("type") in ("money", "decimal") else 0
        value = result_cell(c, raw, tz=workspace.timezone, pretty=True)
        out.append((c["label"], value))
    return out[:6]
