from django.urls import path

from .views import LedgerDetailView, LedgerImageView, LedgerListView

ws = "workspaces/<uuid:workspace_id>/"

urlpatterns = [
    path(f"{ws}ledgers/", LedgerListView.as_view(), name="ledgers"),
    path(f"{ws}ledgers/<uuid:page_id>/", LedgerDetailView.as_view(), name="ledger"),
    path(f"{ws}ledgers/<uuid:page_id>/image/", LedgerImageView.as_view(), name="ledger-image"),
]
