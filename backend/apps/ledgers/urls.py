from django.urls import path

from .views import (
    LedgerBatchContinueView,
    LedgerBatchView,
    LedgerDetailView,
    LedgerImageView,
    LedgerImportView,
    LedgerListView,
)

ws = "workspaces/<uuid:workspace_id>/"

urlpatterns = [
    path(f"{ws}ledgers/", LedgerListView.as_view(), name="ledgers"),
    path(f"{ws}ledgers/batches/<uuid:batch>/", LedgerBatchView.as_view(), name="ledger-batch"),
    path(
        f"{ws}ledgers/batches/<uuid:batch>/continue/",
        LedgerBatchContinueView.as_view(),
        name="ledger-batch-continue",
    ),
    path(f"{ws}ledgers/<uuid:page_id>/", LedgerDetailView.as_view(), name="ledger"),
    path(f"{ws}ledgers/<uuid:page_id>/image/", LedgerImageView.as_view(), name="ledger-image"),
    path(f"{ws}ledgers/<uuid:page_id>/import/", LedgerImportView.as_view(), name="ledger-import"),
]
