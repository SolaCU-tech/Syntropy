from django.urls import path

from apps.schema_registry.views import ActiveSchemaView

from .member_views import (
    InvitationAcceptView,
    InvitationDetailView,
    InvitationPreviewView,
    InviteView,
    MemberDetailView,
    MemberListView,
)
from .views import WorkspaceDetailView, WorkspaceListView

ws = "workspaces/<uuid:workspace_id>/"

urlpatterns = [
    path("workspaces/", WorkspaceListView.as_view(), name="workspace-list"),
    path("workspaces/<uuid:workspace_id>/", WorkspaceDetailView.as_view(), name="workspace-detail"),
    path(
        "workspaces/<uuid:workspace_id>/schema/",
        ActiveSchemaView.as_view(),
        name="workspace-schema",
    ),
    path(f"{ws}members/", MemberListView.as_view(), name="members"),
    path(f"{ws}members/invite/", InviteView.as_view(), name="members-invite"),
    path(f"{ws}members/<int:member_id>/", MemberDetailView.as_view(), name="member"),
    path(
        f"{ws}invitations/<uuid:invitation_id>/",
        InvitationDetailView.as_view(),
        name="invitation",
    ),
    path("invitations/accept/", InvitationAcceptView.as_view(), name="invitation-accept"),
    path("invitations/<str:token>/", InvitationPreviewView.as_view(), name="invitation-preview"),
]
