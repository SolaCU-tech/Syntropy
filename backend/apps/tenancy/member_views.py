"""Members and invitations (spec section 15: Settings, members and roles)."""

from django.shortcuts import get_object_or_404
from django.utils import timezone
from drf_spectacular.utils import extend_schema
from rest_framework import status
from rest_framework.permissions import AllowAny, IsAuthenticated
from rest_framework.request import Request
from rest_framework.response import Response
from rest_framework.throttling import ScopedRateThrottle
from rest_framework.views import APIView

from . import members
from .api import WorkspaceScopedAPIView
from .models import Invitation, Membership
from .permissions import Action
from .serializers import (
    AcceptSerializer,
    InvitationPreviewSerializer,
    InviteRequestSerializer,
    MembersSerializer,
    MemberUpdateSerializer,
    WorkspaceSerializer,
)


def _name(user) -> str | None:
    return (user.get_full_name() or user.get_username()) if user else None


def _members_body(workspace, me) -> dict:
    now = timezone.now()
    return {
        "members": [
            {
                "id": m.pk,
                "user_id": m.user_id,
                "name": _name(m.user),
                "email": m.user.email,
                "role": m.role,
                "table_access": m.table_access if m.allowed_tables is not None else None,
                "joined_at": m.created_at,
                "is_you": m.user_id == me.pk,
            }
            for m in Membership.objects.filter(workspace=workspace)
            .select_related("user")
            .order_by("created_at")
        ],
        "invitations": [
            {
                "id": i.id,
                "email": i.email,
                "role": i.role,
                "table_access": i.table_access,
                "invited_by": _name(i.invited_by),
                "created_at": i.created_at,
                "expires_at": i.expires_at,
                "expired": i.expires_at < now,
            }
            for i in Invitation.objects.filter(
                workspace=workspace, accepted_at__isnull=True
            ).select_related("invited_by")
        ],
    }


class MemberListView(WorkspaceScopedAPIView):
    required_action = Action.MANAGE_MEMBERS

    @extend_schema(operation_id="members_list", responses=MembersSerializer)
    def get(self, request: Request, workspace_id: str) -> Response:
        return Response(_members_body(self.workspace_context.workspace, request.user))


class InviteView(WorkspaceScopedAPIView):
    required_action = Action.MANAGE_MEMBERS
    throttle_classes = [ScopedRateThrottle]
    throttle_scope = "invite"

    @extend_schema(
        operation_id="members_invite",
        request=InviteRequestSerializer,
        responses={201: MembersSerializer},
    )
    def post(self, request: Request, workspace_id: str) -> Response:
        body = InviteRequestSerializer(data=request.data)
        body.is_valid(raise_exception=True)
        context = self.workspace_context
        members.invite(context.workspace, request.user, context.role, **body.validated_data)
        return Response(
            _members_body(context.workspace, request.user), status=status.HTTP_201_CREATED
        )


class InvitationDetailView(WorkspaceScopedAPIView):
    required_action = Action.MANAGE_MEMBERS

    @extend_schema(operation_id="members_invitation_revoke", responses={204: None})
    def delete(self, request: Request, workspace_id: str, invitation_id) -> Response:
        invitation = get_object_or_404(
            Invitation,
            pk=invitation_id,
            workspace=self.workspace_context.workspace,
            accepted_at__isnull=True,
        )
        members.revoke(invitation, request.user)
        return Response(status=status.HTTP_204_NO_CONTENT)


class MemberDetailView(WorkspaceScopedAPIView):
    required_action = Action.MANAGE_MEMBERS

    def membership(self, member_id) -> Membership:
        return get_object_or_404(
            Membership.objects.select_related("user", "workspace"),
            pk=member_id,
            workspace=self.workspace_context.workspace,
        )

    @extend_schema(
        operation_id="members_update", request=MemberUpdateSerializer, responses=MembersSerializer
    )
    def patch(self, request: Request, workspace_id: str, member_id: int) -> Response:
        body = MemberUpdateSerializer(data=request.data)
        body.is_valid(raise_exception=True)
        data = body.validated_data
        context = self.workspace_context
        members.change_member(
            self.membership(member_id),
            request.user,
            context.role,
            role=data.get("role"),
            table_access=data.get("table_access", ...),
        )
        return Response(_members_body(context.workspace, request.user))

    @extend_schema(operation_id="members_remove", responses={204: None})
    def delete(self, request: Request, workspace_id: str, member_id: int) -> Response:
        members.remove_member(self.membership(member_id), request.user, self.workspace_context.role)
        return Response(status=status.HTTP_204_NO_CONTENT)


class InvitationPreviewView(APIView):
    """What an invitation is for, so the accept page can say so before sign-in."""

    permission_classes = [AllowAny]

    @extend_schema(operation_id="invitation_preview", responses=InvitationPreviewSerializer)
    def get(self, request: Request, token: str) -> Response:
        invitation = members.find_invitation(token)
        return Response(
            {
                "workspace_name": invitation.workspace.name,
                "invited_by": _name(invitation.invited_by),
                "email": invitation.email,
                "role": invitation.role,
                "expired": invitation.expires_at < timezone.now(),
            }
        )


class InvitationAcceptView(APIView):
    permission_classes = [IsAuthenticated]

    @extend_schema(
        operation_id="invitation_accept", request=AcceptSerializer, responses=WorkspaceSerializer
    )
    def post(self, request: Request) -> Response:
        body = AcceptSerializer(data=request.data)
        body.is_valid(raise_exception=True)
        membership = members.accept(body.validated_data["token"], request.user)
        workspace = membership.workspace
        workspace.role = membership.role
        allowed = membership.allowed_tables
        workspace.table_access = sorted(allowed) if allowed is not None else None
        return Response(WorkspaceSerializer(workspace).data)
