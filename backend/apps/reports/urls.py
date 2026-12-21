from django.urls import path

from .views import (
    DashboardDetailView,
    DashboardListView,
    ReportDetailView,
    ReportListView,
    ReportRunView,
    ReportScheduleView,
)

ws = "workspaces/<uuid:workspace_id>/"

urlpatterns = [
    path(f"{ws}reports/", ReportListView.as_view(), name="reports"),
    path(f"{ws}reports/<uuid:report_id>/", ReportDetailView.as_view(), name="report"),
    path(f"{ws}reports/<uuid:report_id>/run/", ReportRunView.as_view(), name="report-run"),
    path(
        f"{ws}reports/<uuid:report_id>/schedule/",
        ReportScheduleView.as_view(),
        name="report-schedule",
    ),
    path(f"{ws}dashboards/", DashboardListView.as_view(), name="dashboards"),
    path(
        f"{ws}dashboards/<uuid:dashboard_id>/",
        DashboardDetailView.as_view(),
        name="dashboard",
    ),
]
