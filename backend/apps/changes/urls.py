from django.urls import path

from .views import (
    ChangeApproveView,
    ChangeDeclineView,
    ChangeDetailView,
    ChangeLaterView,
    ChangeListView,
    ChangeUndoView,
)

ws = "workspaces/<uuid:workspace_id>/changes/"
one = ws + "<uuid:proposal_id>/"

urlpatterns = [
    path(ws, ChangeListView.as_view(), name="changes"),
    path(one, ChangeDetailView.as_view(), name="change"),
    path(one + "approve/", ChangeApproveView.as_view(), name="change-approve"),
    path(one + "decline/", ChangeDeclineView.as_view(), name="change-decline"),
    path(one + "later/", ChangeLaterView.as_view(), name="change-later"),
    path(one + "undo/", ChangeUndoView.as_view(), name="change-undo"),
]
