from django.db import transaction
from django.shortcuts import get_object_or_404
from django.utils import timezone
from drf_spectacular.utils import extend_schema
from rest_framework import status
from rest_framework.exceptions import ValidationError
from rest_framework.parsers import MultiPartParser
from rest_framework.request import Request
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.tenancy.api import WorkspaceScopedAPIView
from apps.tenancy.permissions import Action
from apps.tenancy.services import create_workspace

from . import activation, services
from .models import BusinessProfile, GenerationJob, SourceFile
from .review import build_review
from .serializers import (
    BusinessProfileSerializer,
    GenerationJobSerializer,
    OnboardingStartResponseSerializer,
    OnboardingStartSerializer,
    ResolveSerializer,
    ReviewSerializer,
    SourceFileSerializer,
    SourceFileUpdateSerializer,
    StructureSerializer,
    UploadSerializer,
)
from .uploads import delete_upload, store_upload


class OnboardingStartView(APIView):
    """Onboarding step 2: name the business. Creates the organization and workspace."""

    @extend_schema(
        operation_id="onboarding_start",
        request=OnboardingStartSerializer,
        responses={201: OnboardingStartResponseSerializer},
    )
    def post(self, request: Request) -> Response:
        data = OnboardingStartSerializer(data=request.data)
        data.is_valid(raise_exception=True)
        v = data.validated_data
        with transaction.atomic():
            workspace = create_workspace(request.user, v["business_name"])
            workspace.currency = v.get("currency") or "NGN"
            workspace.save(update_fields=["currency"])
            profile = BusinessProfile.objects.create(
                workspace=workspace,
                business_type=v["business_type"],
                size=v.get("size", ""),
                step=BusinessProfile.Step.DESCRIBE,
            )
        workspace.role = "owner"
        return Response(
            OnboardingStartResponseSerializer({"workspace": workspace, "profile": profile}).data,
            status=status.HTTP_201_CREATED,
        )


class OnboardingView(WorkspaceScopedAPIView):
    """Onboarding steps 3 to 5: the description, the no-files choice and AI consent."""

    @extend_schema(operation_id="onboarding_retrieve", responses=BusinessProfileSerializer)
    def get(self, request: Request, workspace_id: str) -> Response:
        profile = services.profile_for(self.workspace_context.workspace)
        return Response(BusinessProfileSerializer(profile).data)

    @extend_schema(
        operation_id="onboarding_update",
        request=BusinessProfileSerializer,
        responses=BusinessProfileSerializer,
    )
    def patch(self, request: Request, workspace_id: str) -> Response:
        self.workspace_context.require(Action.IMPORT_DATA)
        profile = services.profile_for(self.workspace_context.workspace)
        serializer = BusinessProfileSerializer(profile, data=request.data, partial=True)
        serializer.is_valid(raise_exception=True)
        consent = serializer.validated_data.pop("consent", None)
        serializer.save()
        if consent is True and profile.consent_at is None:
            profile.consent_at = timezone.now()
            profile.consent_by = request.user
            profile.save(update_fields=["consent_at", "consent_by"])
        elif consent is False:
            profile.consent_at = None
            profile.save(update_fields=["consent_at"])
        return Response(BusinessProfileSerializer(profile).data)


class SourceFileListView(WorkspaceScopedAPIView):
    parser_classes = [MultiPartParser]

    @extend_schema(operation_id="source_files_list", responses=SourceFileSerializer(many=True))
    def get(self, request: Request, workspace_id: str) -> Response:
        files = SourceFile.objects.filter(
            workspace=self.workspace_context.workspace, purpose=SourceFile.Purpose.ONBOARDING
        )
        return Response(SourceFileSerializer(files, many=True).data)

    @extend_schema(
        operation_id="source_files_upload",
        request={"multipart/form-data": UploadSerializer},
        responses={201: SourceFileSerializer},
    )
    def post(self, request: Request, workspace_id: str) -> Response:
        self.workspace_context.require(Action.IMPORT_DATA)
        _require_setup(self.workspace_context.workspace)
        upload = UploadSerializer(data=request.data)
        upload.is_valid(raise_exception=True)
        source = store_upload(
            self.workspace_context.workspace, request.user, upload.validated_data["file"]
        )
        return Response(SourceFileSerializer(source).data, status=status.HTTP_201_CREATED)


class SourceFileDetailView(WorkspaceScopedAPIView):
    required_action = Action.IMPORT_DATA

    def _file(self, file_id) -> SourceFile:
        return get_object_or_404(
            SourceFile,
            pk=file_id,
            workspace=self.workspace_context.workspace,
            purpose=SourceFile.Purpose.ONBOARDING,
        )

    @extend_schema(
        operation_id="source_files_update",
        request=SourceFileUpdateSerializer,
        responses=SourceFileSerializer,
    )
    def patch(self, request: Request, workspace_id: str, file_id: str) -> Response:
        _require_setup(self.workspace_context.workspace)
        source = self._file(file_id)
        data = SourceFileUpdateSerializer(data=request.data)
        data.is_valid(raise_exception=True)
        names = {s["name"] for s in source.profile}
        source.excluded_sheets = [n for n in data.validated_data["excluded_sheets"] if n in names]
        source.save(update_fields=["excluded_sheets"])
        return Response(SourceFileSerializer(source).data)

    @extend_schema(operation_id="source_files_delete", responses={204: None})
    def delete(self, request: Request, workspace_id: str, file_id: str) -> Response:
        _require_setup(self.workspace_context.workspace)
        delete_upload(self._file(file_id))
        return Response(status=status.HTTP_204_NO_CONTENT)


def _require_setup(workspace) -> None:
    if GenerationJob.objects.filter(workspace=workspace, status__in=["queued", "running"]).exists():
        raise ValidationError({"non_field": ["Your workspace is being built; wait a moment."]})


class GenerationJobListView(WorkspaceScopedAPIView):
    @extend_schema(operation_id="generation_jobs_latest", responses=GenerationJobSerializer)
    def get(self, request: Request, workspace_id: str) -> Response:
        job = GenerationJob.objects.filter(workspace=self.workspace_context.workspace).first()
        if job is None:
            return Response(
                {"code": "not_found", "message": "No build yet."}, status=status.HTTP_404_NOT_FOUND
            )
        return Response(GenerationJobSerializer(job).data)

    @extend_schema(
        operation_id="generation_jobs_start", request=None, responses={201: GenerationJobSerializer}
    )
    def post(self, request: Request, workspace_id: str) -> Response:
        self.workspace_context.require(Action.IMPORT_DATA)
        job = services.start_generation(self.workspace_context.workspace, request.user)
        job.refresh_from_db()
        return Response(GenerationJobSerializer(job).data, status=status.HTTP_201_CREATED)


class GenerationJobDetailView(WorkspaceScopedAPIView):
    def _job(self, job_id) -> GenerationJob:
        return get_object_or_404(
            GenerationJob, pk=job_id, workspace=self.workspace_context.workspace
        )

    @extend_schema(operation_id="generation_jobs_retrieve", responses=GenerationJobSerializer)
    def get(self, request: Request, workspace_id: str, job_id: str) -> Response:
        return Response(GenerationJobSerializer(self._job(job_id)).data)


class GenerationJobRetryView(WorkspaceScopedAPIView):
    required_action = Action.IMPORT_DATA

    @extend_schema(
        operation_id="generation_jobs_retry", request=None, responses={201: GenerationJobSerializer}
    )
    def post(self, request: Request, workspace_id: str, job_id: str) -> Response:
        job = get_object_or_404(
            GenerationJob, pk=job_id, workspace=self.workspace_context.workspace
        )
        job = services.retry_generation(job, request.user)
        job.refresh_from_db()
        return Response(GenerationJobSerializer(job).data, status=status.HTTP_201_CREATED)


class _ReviewBase(WorkspaceScopedAPIView):
    required_action = Action.IMPORT_DATA

    def _job(self) -> GenerationJob:
        job = (
            GenerationJob.objects.filter(
                workspace=self.workspace_context.workspace, status=GenerationJob.Status.READY
            )
            .select_related("draft", "workspace")
            .first()
        )
        if job is None:
            raise ValidationError({"non_field": ["There's nothing to review yet."]})
        return job


class ReviewView(_ReviewBase):
    """Everything the review screen shows (spec section 17)."""

    @extend_schema(operation_id="review_retrieve", responses=ReviewSerializer)
    def get(self, request: Request, workspace_id: str) -> Response:
        return Response(ReviewSerializer(build_review(self._job())).data)


class ReviewResolveView(_ReviewBase):
    @extend_schema(
        operation_id="review_items_resolve", request=ResolveSerializer, responses=ReviewSerializer
    )
    def post(self, request: Request, workspace_id: str) -> Response:
        data = ResolveSerializer(data=request.data)
        data.is_valid(raise_exception=True)
        job = self._job()
        decisions = [
            {**d, "item": str(d["item"])} if "item" in d else d
            for d in data.validated_data["decisions"]
        ]
        services.resolve_items(job, request.user, decisions)
        return Response(ReviewSerializer(build_review(job)).data)


class ReviewStructureView(_ReviewBase):
    @extend_schema(
        operation_id="review_structure_edit",
        request=StructureSerializer,
        responses=ReviewSerializer,
    )
    def post(self, request: Request, workspace_id: str) -> Response:
        data = StructureSerializer(data=request.data)
        data.is_valid(raise_exception=True)
        job = self._job()
        services.edit_structure(job, request.user, data.validated_data["operations"])
        return Response(ReviewSerializer(build_review(job)).data)


class ActivateView(WorkspaceScopedAPIView):
    """Activate workspace: publish the design and import the records (spec section 17).

    Owner or admin only. Returns at once; poll the latest generation job's
    ``activation_status`` until it is ``done`` or ``failed``."""

    required_action = Action.ACTIVATE_WORKSPACE

    @extend_schema(
        operation_id="workspace_activate", request=None, responses={202: GenerationJobSerializer}
    )
    def post(self, request: Request, workspace_id: str) -> Response:
        job = activation.start_activation(self.workspace_context.workspace, request.user)
        job.refresh_from_db()
        return Response(GenerationJobSerializer(job).data, status=status.HTTP_202_ACCEPTED)
