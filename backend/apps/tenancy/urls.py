from django.urls import path

from apps.schema_registry.views import (
    ActiveSchemaView,
    FieldRuleView,
    RuleConfirmView,
    RulePreviewView,
    TableRulesView,
)

from .member_views import (
    InvitationAcceptView,
    InvitationDetailView,
    InvitationPreviewView,
    InviteView,
    MemberDetailView,
    MemberListView,
)
from .views import (
    DeletedWorkspaceListView,
    MySettingsView,
    WorkspaceDeleteView,
    WorkspaceDetailView,
    WorkspaceListView,
    WorkspaceRestoreView,
)

ws = "workspaces/<uuid:workspace_id>/"

urlpatterns = [
    path("workspaces/", WorkspaceListView.as_view(), name="workspace-list"),
    path("workspaces/deleted/", DeletedWorkspaceListView.as_view(), name="workspace-deleted"),
    path("workspaces/<uuid:workspace_id>/", WorkspaceDetailView.as_view(), name="workspace-detail"),
    path(f"{ws}delete/", WorkspaceDeleteView.as_view(), name="workspace-delete"),
    path(f"{ws}me/", MySettingsView.as_view(), name="my-settings"),
    path(f"{ws}restore/", WorkspaceRestoreView.as_view(), name="workspace-restore"),
    path(
        "workspaces/<uuid:workspace_id>/schema/",
        ActiveSchemaView.as_view(),
        name="workspace-schema",
    ),
    path(f"{ws}tables/<str:table_id>/rules/", TableRulesView.as_view(), name="table-rules"),
    path(
        f"{ws}tables/<str:table_id>/rules/<str:field_id>/",
        FieldRuleView.as_view(),
        name="table-rule",
    ),
    path(
        f"{ws}tables/<str:table_id>/rules/<str:field_id>/preview/",
        RulePreviewView.as_view(),
        name="table-rule-preview",
    ),
    path(
        f"{ws}tables/<str:table_id>/rules/<str:field_id>/confirm/",
        RuleConfirmView.as_view(),
        name="table-rule-confirm",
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
