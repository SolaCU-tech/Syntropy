"""Saved reports: list, create, edit, delete and run (spec sections 11 and 19)."""

from django.http import Http404
from django.shortcuts import get_object_or_404
from drf_spectacular.utils import OpenApiResponse, extend_schema
from rest_framework import status
from rest_framework.request import Request
from rest_framework.response import Response
from rest_framework.throttling import ScopedRateThrottle

from apps.core.exceptions import ErrorSerializer
from apps.query.compiler import QueryError
from apps.storage.errors import StorageError
from apps.tenancy.api import WorkspaceScopedAPIView
from apps.tenancy.permissions import Action

from .models import Dashboard, Report
from .serializers import (
    DashboardSerializer,
    ReportRunSerializer,
    ReportScheduleSerializer,
    ReportSerializer,
    RunRequestSerializer,
)
from .services import check_definition, run_report

_ERROR = OpenApiResponse(ErrorSerializer)


def _invalid(exc: QueryError) -> Response:
    return Response(
        {
            "code": "invalid_query",
            "message": "That report can't be run as it is.",
            "details": exc.details,
        },
        status=status.HTTP_400_BAD_REQUEST,
    )


def _no_schema(exc: StorageError) -> Response:
    return Response(
        {"code": exc.code, "message": exc.message, "details": exc.details or {}},
        status=status.HTTP_404_NOT_FOUND,
    )


class _Base(WorkspaceScopedAPIView):
    _actions = {
        "GET": Action.ASK_AND_RUN_REPORTS,
        "POST": Action.SAVE_REPORTS,
        "PATCH": Action.SAVE_REPORTS,
        "DELETE": Action.SAVE_REPORTS,
    }

    @property
    def required_action(self) -> Action:  # type: ignore[override]
        return self._actions.get(self.request.method, Action.ASK_AND_RUN_REPORTS)

    def report(self, report_id) -> Report:
        report = get_object_or_404(
            Report.objects.select_related("workspace"),
            pk=report_id,
            workspace=self.workspace_context.workspace,
        )
        if not self.workspace_context.can_see_table(str((report.query or {}).get("table"))):
            raise Http404
        return report

    def save(self, serializer: ReportSerializer, **extra) -> Response | None:
        workspace = self.workspace_context.workspace
        data = {
            **(serializer.instance and _current(serializer.instance) or {}),
            **serializer.validated_data,
        }
        try:
            check_definition(
                workspace,
                data.get("query"),
                data.get("date_field"),
                self.workspace_context.allowed_tables,
            )
        except QueryError as exc:
            return _invalid(exc)
        except StorageError as exc:
            return _no_schema(exc)
        from apps.storage.schema import active_schema

        # Pinning isn't worth a line in Activity; a new or changed question is.
        worth_logging = serializer.instance is None or bool(
            {"query", "title", "date_field"} & set(serializer.validated_data)
        )
        report = serializer.save(
            workspace=workspace,
            schema_version=active_schema(workspace).version.number,
            **extra,
        )
        from apps.audit.log import record

        if not worth_logging:
            return None
        record(
            workspace,
            "report_saved",
            f"Saved the report {report.title}",
            actor=self.request.user,
            table_id=str((report.query or {}).get("table") or ""),
            data={"report_id": str(report.id)},
        )
        return None


def _current(report: Report) -> dict:
    return {"query": report.query, "date_field": report.date_field}


class ReportListView(_Base):
    @extend_schema(operation_id="reports_list", responses=ReportSerializer(many=True))
    def get(self, request: Request, workspace_id: str) -> Response:
        reports = [
            r
            for r in Report.objects.filter(workspace=self.workspace_context.workspace)
            if self.workspace_context.can_see_table(str((r.query or {}).get("table")))
        ]
        return Response(ReportSerializer(reports, many=True).data)

    @extend_schema(
        operation_id="reports_create",
        request=ReportSerializer,
        responses={201: ReportSerializer, 400: _ERROR},
    )
    def post(self, request: Request, workspace_id: str) -> Response:
        serializer = ReportSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        problem = self.save(serializer, created_by=request.user)
        if problem is not None:
            return problem
        return Response(serializer.data, status=status.HTTP_201_CREATED)


class ReportDetailView(_Base):
    @extend_schema(operation_id="reports_retrieve", responses=ReportSerializer)
    def get(self, request: Request, workspace_id: str, report_id) -> Response:
        return Response(ReportSerializer(self.report(report_id)).data)

    @extend_schema(
        operation_id="reports_partial_update",
        request=ReportSerializer,
        responses={200: ReportSerializer, 400: _ERROR},
    )
    def patch(self, request: Request, workspace_id: str, report_id) -> Response:
        serializer = ReportSerializer(self.report(report_id), data=request.data, partial=True)
        serializer.is_valid(raise_exception=True)
        problem = self.save(serializer)
        if problem is not None:
            return problem
        return Response(serializer.data)

    @extend_schema(operation_id="reports_destroy", responses={204: None})
    def delete(self, request: Request, workspace_id: str, report_id) -> Response:
        report = self.report(report_id)
        from apps.audit.log import record

        record(
            report.workspace,
            "report_deleted",
            f"Deleted the report {report.title}",
            actor=request.user,
            table_id=str((report.query or {}).get("table") or ""),
        )
        report.delete()
        return Response(status=status.HTTP_204_NO_CONTENT)


class ReportRunView(_Base):
    """Run a report for a period: no AI call, just the saved query (spec section 19)."""

    _actions = {"POST": Action.ASK_AND_RUN_REPORTS}
    throttle_classes = [ScopedRateThrottle]
    throttle_scope = "query"

    @extend_schema(
        operation_id="reports_run",
        request=RunRequestSerializer,
        responses={200: ReportRunSerializer, 400: _ERROR},
    )
    def post(self, request: Request, workspace_id: str, report_id) -> Response:
        report = self.report(report_id)
        body = RunRequestSerializer(data=request.data)
        body.is_valid(raise_exception=True)
        args = body.validated_data
        try:
            run = run_report(
                report,
                period=args.get("period"),
                start=args.get("start"),
                end=args.get("end"),
                compare=args["compare"],
                allowed_tables=self.workspace_context.allowed_tables,
            )
        except QueryError as exc:
            return _invalid(exc)
        except StorageError as exc:
            return _no_schema(exc)
        return Response(
            ReportRunSerializer(
                {
                    "report": report,
                    "period": run.period.as_dict(),
                    "previous_period": run.previous_period.as_dict()
                    if run.previous_period
                    else None,
                    "result": run.result.as_dict(),
                    "totals": run.totals.as_dict() if run.totals else None,
                    "previous_totals": run.previous_totals.as_dict()
                    if run.previous_totals
                    else None,
                    "margins": {
                        "rows": run.margins[0].as_dict(),
                        "columns": run.margins[1].as_dict(),
                    }
                    if run.margins
                    else None,
                }
            ).data
        )


class ReportScheduleView(_Base):
    """Email me this report (Phase 7): the requesting owner's or admin's own schedule."""

    _actions = {"GET": Action.EXPORT, "PUT": Action.EXPORT}

    def _membership(self):
        from apps.tenancy.models import Membership

        return Membership.objects.get(
            workspace=self.workspace_context.workspace, user=self.request.user
        )

    @extend_schema(operation_id="reports_schedule_retrieve", responses=ReportScheduleSerializer)
    def get(self, request: Request, workspace_id: str, report_id) -> Response:
        report = self.report(report_id)
        schedule = report.schedules.filter(membership=self._membership()).first()
        return Response({"frequency": schedule.frequency if schedule else None})

    @extend_schema(
        operation_id="reports_schedule_update",
        request=ReportScheduleSerializer,
        responses=ReportScheduleSerializer,
    )
    def put(self, request: Request, workspace_id: str, report_id) -> Response:
        from .models import ReportSchedule

        report = self.report(report_id)
        body = ReportScheduleSerializer(data=request.data)
        body.is_valid(raise_exception=True)
        frequency = body.validated_data["frequency"]
        membership = self._membership()
        if frequency is None:
            report.schedules.filter(membership=membership).delete()
        else:
            ReportSchedule.objects.update_or_create(
                report=report, membership=membership, defaults={"frequency": frequency}
            )
        return Response({"frequency": frequency})


# --- Custom dashboards (FR-24) --------------------------------------------------------------------


class _DashboardBase(_Base):
    def dashboard(self, dashboard_id) -> Dashboard:
        return get_object_or_404(
            Dashboard, pk=dashboard_id, workspace=self.workspace_context.workspace
        )

    def hidden(self) -> set[str]:
        """Reports this member can't see (their table isn't granted to them)."""
        return {
            str(r.id)
            for r in Report.objects.filter(workspace=self.workspace_context.workspace)
            if not self.workspace_context.can_see_table(str((r.query or {}).get("table")))
        }

    def shown(self, dashboard: Dashboard) -> dict:
        """The dashboard with only the tiles this member can see, of reports that exist."""
        data = DashboardSerializer(dashboard, context=self.context()).data
        hidden = self.hidden()
        existing = {
            str(i)
            for i in Report.objects.filter(workspace=dashboard.workspace_id).values_list(
                "id", flat=True
            )
        }
        data["tiles"] = [
            t for t in data["tiles"] if t["report"] in existing and t["report"] not in hidden
        ]
        return data

    def context(self) -> dict:
        return {"workspace": self.workspace_context.workspace}


class DashboardListView(_DashboardBase):
    @extend_schema(operation_id="dashboards_list", responses=DashboardSerializer(many=True))
    def get(self, request: Request, workspace_id: str) -> Response:
        dashboards = Dashboard.objects.filter(workspace=self.workspace_context.workspace)
        return Response([self.shown(d) for d in dashboards])

    @extend_schema(
        operation_id="dashboards_create",
        request=DashboardSerializer,
        responses={201: DashboardSerializer, 400: _ERROR},
    )
    def post(self, request: Request, workspace_id: str) -> Response:
        serializer = DashboardSerializer(data=request.data, context=self.context())
        serializer.is_valid(raise_exception=True)
        hidden = self.hidden()
        if any(t["report"] in hidden for t in serializer.validated_data.get("tiles", [])):
            raise Http404
        dashboard = serializer.save(
            workspace=self.workspace_context.workspace, created_by=request.user
        )
        return Response(self.shown(dashboard), status=status.HTTP_201_CREATED)


class DashboardDetailView(_DashboardBase):
    @extend_schema(operation_id="dashboards_retrieve", responses=DashboardSerializer)
    def get(self, request: Request, workspace_id: str, dashboard_id) -> Response:
        return Response(self.shown(self.dashboard(dashboard_id)))

    @extend_schema(
        operation_id="dashboards_partial_update",
        request=DashboardSerializer,
        responses={200: DashboardSerializer, 400: _ERROR},
    )
    def patch(self, request: Request, workspace_id: str, dashboard_id) -> Response:
        dashboard = self.dashboard(dashboard_id)
        serializer = DashboardSerializer(
            dashboard, data=request.data, partial=True, context=self.context()
        )
        serializer.is_valid(raise_exception=True)
        if "tiles" in serializer.validated_data:
            hidden = self.hidden()
            tiles = serializer.validated_data["tiles"]
            if any(t["report"] in hidden for t in tiles):
                raise Http404
            # Tiles of reports this member can't see stay where they were.
            kept = [t for t in dashboard.tiles if t.get("report") in hidden]
            serializer.validated_data["tiles"] = tiles + kept
        dashboard = serializer.save()
        return Response(self.shown(dashboard))

    @extend_schema(operation_id="dashboards_destroy", responses={204: None})
    def delete(self, request: Request, workspace_id: str, dashboard_id) -> Response:
        self.dashboard(dashboard_id).delete()
        return Response(status=status.HTTP_204_NO_CONTENT)
