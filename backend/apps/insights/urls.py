from django.urls import path

from .views import (
    InsightDismissView,
    InsightListView,
    InsightRefreshView,
    InsightSnoozeView,
    KpiView,
)

ws = "workspaces/<uuid:workspace_id>/"

urlpatterns = [
    path(f"{ws}insights/", InsightListView.as_view(), name="insights"),
    path(f"{ws}insights/refresh/", InsightRefreshView.as_view(), name="insights-refresh"),
    path(
        f"{ws}insights/<uuid:insight_id>/dismiss/",
        InsightDismissView.as_view(),
        name="insight-dismiss",
    ),
    path(
        f"{ws}insights/<uuid:insight_id>/snooze/",
        InsightSnoozeView.as_view(),
        name="insight-snooze",
    ),
    path(f"{ws}kpis/", KpiView.as_view(), name="kpis"),
]
