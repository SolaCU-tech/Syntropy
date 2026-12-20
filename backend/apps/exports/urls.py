from django.urls import path

from .views import ReportExportView, TableExportView

ws = "workspaces/<uuid:workspace_id>/"

urlpatterns = [
    path(f"{ws}tables/<str:table_id>/export/", TableExportView.as_view(), name="table-export"),
    path(
        f"{ws}reports/<uuid:report_id>/export/<str:kind>/",
        ReportExportView.as_view(),
        name="report-export",
    ),
]
