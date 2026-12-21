"""Change proposals: list them, and approve, decline, set aside or undo one (spec section 19).

Owners and admins see proposals and can decline or set them aside; only the owner approves
or undoes (spec section 5, "Approve schema changes").
"""

from django.shortcuts import get_object_or_404
from drf_spectacular.utils import OpenApiParameter, OpenApiResponse, extend_schema
from rest_framework import status
from rest_framework.request import Request
from rest_framework.response import Response
from rest_framework.throttling import ScopedRateThrottle

from apps.core.exceptions import ErrorSerializer
from apps.tenancy.api import WorkspaceScopedAPIView
from apps.tenancy.permissions import Action

from . import engine
from .models import ChangeProposal
from .operations import ChangeError
from .serializers import (
    ChangeProposalSerializer,
    QualitySerializer,
    RestructureRequestSerializer,
    ScanResultSerializer,
)

_ERROR = OpenApiResponse(ErrorSerializer)
STATUS_GROUPS = {
    "open": list(ChangeProposal.OPEN),
    "pending": [ChangeProposal.Status.PENDING],
    "later": [ChangeProposal.Status.LATER],
    "done": [
        ChangeProposal.Status.APPLIED,
        ChangeProposal.Status.DECLINED,
        ChangeProposal.Status.FAILED,
        ChangeProposal.Status.UNDONE,
    ],
}


def _problem(code: str, exc: Exception, http=status.HTTP_400_BAD_REQUEST, **extra) -> Response:
    return Response({"code": code, "message": str(exc), **extra}, status=http)


class _Base(WorkspaceScopedAPIView):
    required_action = Action.EDIT_STRUCTURE_LABELS

    def proposal(self, proposal_id) -> ChangeProposal:
        return get_object_or_404(
            ChangeProposal.objects.select_related("workspace"),
            pk=proposal_id,
            workspace=self.workspace_context.workspace,
        )


class ChangeListView(_Base):
    @extend_schema(
        operation_id="changes_list",
        parameters=[
            OpenApiParameter("status", str, enum=list(STATUS_GROUPS), description="Default open."),
            OpenApiParameter("kind", str, enum=[k for k, _ in ChangeProposal.Kind.choices]),
        ],
        responses=ChangeProposalSerializer(many=True),
    )
    def get(self, request: Request, workspace_id: str) -> Response:
        workspace = self.workspace_context.workspace
        engine.wake_later(workspace)
        group = STATUS_GROUPS.get(
            request.query_params.get("status") or "open", STATUS_GROUPS["open"]
        )
        qs = ChangeProposal.objects.filter(workspace=workspace, status__in=group)
        if request.query_params.get("kind"):
            qs = qs.filter(kind=request.query_params["kind"])
        return Response(ChangeProposalSerializer(qs[:200], many=True).data)

    @extend_schema(
        operation_id="changes_restructure",
        request=RestructureRequestSerializer,
        responses={201: ChangeProposalSerializer, 400: _ERROR},
        description="Propose a restructuring change (Phase 7). It waits for the owner's "
        "approval like any suggestion; the data is checked now and the change refused, with "
        "the reason, if the records don't allow it.",
    )
    def post(self, request: Request, workspace_id: str) -> Response:
        from .operations import RESTRUCTURE_OPS, parse
        from .restructure import title_for

        body = RestructureRequestSerializer(data=request.data)
        body.is_valid(raise_exception=True)
        workspace = self.workspace_context.workspace
        try:
            ops = parse([body.validated_data["operation"]])
            if not isinstance(ops[0], RESTRUCTURE_OPS):
                raise ChangeError("Only a rename, retire, type change, move or split goes here.")
            _version, doc = engine._document(workspace)
            proposal = engine.propose(
                workspace,
                kind=ChangeProposal.Kind.STRUCTURE,
                title=title_for(doc, ops[0]),
                operations=[body.validated_data["operation"]],
                source="manual",
            )
        except ChangeError as exc:
            return _problem("change_refused", exc)
        return Response(ChangeProposalSerializer(proposal).data, status=status.HTTP_201_CREATED)


class ChangeScanView(_Base):
    """Check the data now and add any fixes to the feed (also runs every night)."""

    throttle_classes = [ScopedRateThrottle]
    throttle_scope = "query"

    @extend_schema(
        operation_id="changes_scan",
        request=None,
        responses={200: ScanResultSerializer},
    )
    def post(self, request: Request, workspace_id: str) -> Response:
        from . import arrange, quality, reportideas

        workspace = self.workspace_context.workspace
        made = (
            quality.suggest(workspace) + arrange.suggest(workspace) + reportideas.suggest(workspace)
        )
        return Response({"created": len(made)})


class QualityView(_Base):
    """The data-quality panel (FR-23): each table's findings, worked out now."""

    @extend_schema(operation_id="quality_retrieve", responses={200: QualitySerializer})
    def get(self, request: Request, workspace_id: str) -> Response:
        from .quality import scan

        return Response(scan(self.workspace_context.workspace))


class ChangeDetailView(_Base):
    @extend_schema(operation_id="changes_retrieve", responses=ChangeProposalSerializer)
    def get(self, request: Request, workspace_id: str, proposal_id) -> Response:
        return Response(ChangeProposalSerializer(self.proposal(proposal_id)).data)


class _ActionView(_Base):
    action_name = ""

    def act(self, proposal: ChangeProposal):  # pragma: no cover - overridden
        raise NotImplementedError

    def post(self, request: Request, workspace_id: str, proposal_id) -> Response:
        proposal = self.proposal(proposal_id)
        try:
            self.act(proposal)
        except engine.StaleProposal as exc:
            proposal.refresh_from_db()
            return _problem(
                "structure_changed",
                exc,
                status.HTTP_409_CONFLICT,
                proposal=ChangeProposalSerializer(proposal).data,
            )
        except ChangeError as exc:
            return _problem("change_refused", exc)
        proposal.refresh_from_db()
        return Response(ChangeProposalSerializer(proposal).data)


_ACTION_SCHEMA = {
    "request": None,
    "responses": {200: ChangeProposalSerializer, 400: _ERROR, 409: _ERROR},
}


class ChangeApproveView(_ActionView):
    required_action = Action.APPROVE_SCHEMA_CHANGES

    def act(self, proposal):
        engine.approve(proposal, self.request.user)

    @extend_schema(operation_id="changes_approve", **_ACTION_SCHEMA)
    def post(self, request, workspace_id, proposal_id):
        return super().post(request, workspace_id, proposal_id)


class ChangeDeclineView(_ActionView):
    def act(self, proposal):
        engine.decline(proposal, self.request.user)

    @extend_schema(operation_id="changes_decline", **_ACTION_SCHEMA)
    def post(self, request, workspace_id, proposal_id):
        return super().post(request, workspace_id, proposal_id)


class ChangeLaterView(_ActionView):
    def act(self, proposal):
        engine.later(proposal, self.request.user)

    @extend_schema(operation_id="changes_later", **_ACTION_SCHEMA)
    def post(self, request, workspace_id, proposal_id):
        return super().post(request, workspace_id, proposal_id)


class ChangeUndoView(_ActionView):
    required_action = Action.APPROVE_SCHEMA_CHANGES

    def act(self, proposal):
        engine.undo(proposal, self.request.user)

    @extend_schema(operation_id="changes_undo", **_ACTION_SCHEMA)
    def post(self, request, workspace_id, proposal_id):
        return super().post(request, workspace_id, proposal_id)
