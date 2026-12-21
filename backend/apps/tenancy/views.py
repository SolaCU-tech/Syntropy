from django.db import transaction
from django.db.models import F
from drf_spectacular.utils import extend_schema
from rest_framework import status
from rest_framework.exceptions import NotFound, ValidationError
from rest_framework.request import Request
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.audit.log import record

from .api import WorkspaceScopedAPIView
from .deletion import delete_workspace, deleted_for, purge_after, restore_workspace
from .models import Role, Workspace
from .permissions import Action
from .serializers import (
    DeletedWorkspaceSerializer,
    MySettingsSerializer,
    WorkspaceCreateSerializer,
    WorkspaceDeleteSerializer,
    WorkspaceSerializer,
    WorkspaceUpdateSerializer,
)
from .services import create_workspace


class WorkspaceListView(APIView):
    """The workspaces the signed-in user belongs to, and creating a new one."""

    @extend_schema(operation_id="workspaces_list", responses=WorkspaceSerializer(many=True))
    def get(self, request: Request) -> Response:
        workspaces = (
            Workspace.objects.filter(memberships__user=request.user)
            .exclude(status=Workspace.Status.ARCHIVED)
            .select_related("organization")
            .annotate(role=F("memberships__role"), access=F("memberships__table_access"))
        )
        for w in workspaces:
            w.table_access = None if w.role in ("owner", "admin") else w.access
        return Response(WorkspaceSerializer(workspaces, many=True).data)

    @extend_schema(
        operation_id="workspaces_create",
        request=WorkspaceCreateSerializer,
        responses={201: WorkspaceSerializer},
    )
    def post(self, request: Request) -> Response:
        serializer = WorkspaceCreateSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        workspace = create_workspace(request.user, **serializer.validated_data)
        workspace.role = "owner"
        workspace.table_access = None
        return Response(WorkspaceSerializer(workspace).data, status=status.HTTP_201_CREATED)


class WorkspaceDetailView(WorkspaceScopedAPIView):
    """One workspace the signed-in user belongs to, with their role in it."""

    def body(self) -> dict:
        workspace = self.workspace_context.workspace
        workspace.role = self.workspace_context.role
        allowed = self.workspace_context.allowed_tables
        workspace.table_access = sorted(allowed) if allowed is not None else None
        return WorkspaceSerializer(workspace).data

    @extend_schema(operation_id="workspaces_retrieve", responses=WorkspaceSerializer)
    def get(self, request: Request, workspace_id: str) -> Response:
        return Response(self.body())

    @extend_schema(
        operation_id="workspaces_partial_update",
        request=WorkspaceUpdateSerializer,
        responses=WorkspaceSerializer,
    )
    def patch(self, request: Request, workspace_id: str) -> Response:
        """Owners and admins rename the workspace or change its time zone (section 15)."""
        self.workspace_context.require(Action.MANAGE_MEMBERS)
        body = WorkspaceUpdateSerializer(data=request.data, partial=True)
        body.is_valid(raise_exception=True)
        workspace = self.workspace_context.workspace
        changed = {
            k: [getattr(workspace, k), v]
            for k, v in body.validated_data.items()
            if getattr(workspace, k) != v
        }
        if changed:
            with transaction.atomic():
                for key, (_, new) in changed.items():
                    setattr(workspace, key, new)
                workspace.save(update_fields=list(changed))
                if "currency" in changed:
                    _switch_currency(workspace, changed["currency"][1], request.user)
            labels = {"name": "name", "timezone": "time zone", "currency": "currency"}
            record(
                workspace,
                "settings_changed",
                "Changed the workspace " + " and ".join(labels[k] for k in changed),
                actor=request.user,
                data={"changed": changed},
            )
        return Response(self.body())


class MySettingsView(WorkspaceScopedAPIView):
    """The signed-in member's own settings in this workspace, such as the weekly digest."""

    def body(self) -> dict:
        membership = self.workspace_context.membership
        return MySettingsSerializer(
            {
                "weekly_digest": membership.weekly_digest,
                "digest_available": membership.role in (Role.OWNER, Role.ADMIN),
            }
        ).data

    @extend_schema(operation_id="workspaces_my_settings", responses=MySettingsSerializer)
    def get(self, request: Request, workspace_id: str) -> Response:
        return Response(self.body())

    @extend_schema(
        operation_id="workspaces_my_settings_update",
        request=MySettingsSerializer,
        responses=MySettingsSerializer,
    )
    def patch(self, request: Request, workspace_id: str) -> Response:
        body = MySettingsSerializer(data=request.data, partial=True)
        body.is_valid(raise_exception=True)
        membership = self.workspace_context.membership
        if "weekly_digest" in body.validated_data:
            membership.weekly_digest = body.validated_data["weekly_digest"]
            membership.save(update_fields=["weekly_digest"])
        return Response(self.body())


class WorkspaceDeleteView(WorkspaceScopedAPIView):
    """The owner deletes the business: archived now, purged after WORKSPACE_PURGE_DAYS."""

    required_action = Action.DELETE_WORKSPACE

    @extend_schema(
        operation_id="workspaces_delete",
        request=WorkspaceDeleteSerializer,
        responses=DeletedWorkspaceSerializer,
    )
    def post(self, request: Request, workspace_id: str) -> Response:
        body = WorkspaceDeleteSerializer(data=request.data)
        body.is_valid(raise_exception=True)
        workspace = self.workspace_context.workspace
        if (
            " ".join(body.validated_data["confirm_name"].split()).casefold()
            != " ".join(workspace.name.split()).casefold()
        ):
            raise ValidationError({"confirm_name": ["Type the business name exactly as shown."]})
        workspace = delete_workspace(workspace, request.user)
        return Response(_deleted(workspace))


def _deleted(workspace: Workspace) -> dict:
    return DeletedWorkspaceSerializer(
        {
            "id": workspace.id,
            "name": workspace.name,
            "deleted_at": workspace.deleted_at,
            "purge_after": purge_after(workspace),
        }
    ).data


class DeletedWorkspaceListView(APIView):
    """Businesses the signed-in user owns that were deleted and can still be restored."""

    @extend_schema(
        operation_id="workspaces_deleted_list", responses=DeletedWorkspaceSerializer(many=True)
    )
    def get(self, request: Request) -> Response:
        return Response([_deleted(w) for w in deleted_for(request.user)])


class WorkspaceRestoreView(APIView):
    """An owner restores a deleted business before it is purged."""

    @extend_schema(operation_id="workspaces_restore", request=None, responses=WorkspaceSerializer)
    def post(self, request: Request, workspace_id: str) -> Response:
        workspace = deleted_for(request.user).filter(pk=workspace_id).first()
        if workspace is None:
            raise NotFound("There's no deleted business here that you can restore.")
        workspace = restore_workspace(workspace, request.user)
        workspace.role = "owner"
        workspace.table_access = None
        return Response(WorkspaceSerializer(workspace).data)


def _switch_currency(workspace: Workspace, currency: str, user) -> None:
    """Show money in another currency: every money field of the published structure gets
    the new code, as a new structure version. Amounts are not converted."""
    from apps.schema_registry import registry

    version = registry.get_active_version(workspace)
    if version is None:
        return  # still in setup: the build uses the workspace's currency
    document = registry.to_document(version)
    touched = False
    for table in document.get("tables", []):
        for field in table.get("fields", []):
            if field.get("currency") and field["currency"] != currency:
                field["currency"] = currency
                touched = True
    if touched:
        draft = registry.create_draft(workspace, document, created_by=user)
        registry.publish(draft, published_by=user)
