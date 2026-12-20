from drf_spectacular.types import OpenApiTypes
from drf_spectacular.utils import OpenApiResponse, extend_schema
from rest_framework import serializers
from rest_framework.exceptions import NotFound, ValidationError
from rest_framework.request import Request
from rest_framework.response import Response

from apps.core.exceptions import ErrorSerializer
from apps.tenancy.api import WorkspaceScopedAPIView
from apps.tenancy.permissions import Action

from . import registry, rule_edit
from .ssd import SSD


class NoActiveSchema(NotFound):
    default_detail = "This workspace doesn't have a published structure yet."
    default_code = "no_active_schema"


class ActiveSchemaView(WorkspaceScopedAPIView):
    """The workspace's active (published) schema as an SSD document. Read-only."""

    required_action = Action.VIEW_SCHEMA

    @extend_schema(
        operation_id="workspace_schema_retrieve",
        responses={200: SSD, 404: OpenApiResponse(ErrorSerializer)},
    )
    def get(self, request: Request, workspace_id: str) -> Response:
        version = registry.get_active_version(self.workspace_context.workspace)
        if version is None:
            raise NoActiveSchema()
        return Response(registry.to_document(version))


# --- Worked-out rules in a table's settings (ADR-32) ---------------------------------------


class RuleWriteSerializer(serializers.Serializer):
    formula = serializers.CharField(max_length=1000, allow_blank=False, trim_whitespace=True)


class RulePreviewSerializer(serializers.Serializer):
    words = serializers.CharField()
    kind = serializers.CharField()


class _RulesBase(WorkspaceScopedAPIView):
    required_action = Action.EDIT_STRUCTURE_LABELS

    def run(self, fn, *args):
        try:
            return fn(self.workspace_context.workspace, *args)
        except rule_edit.RuleEditError as exc:
            raise ValidationError({"formula": [str(exc)]}) from None


class TableRulesView(_RulesBase):
    """How each field of a table is worked out, for owners and admins."""

    @extend_schema(operation_id="table_rules_retrieve", responses={200: OpenApiTypes.OBJECT})
    def get(self, request: Request, workspace_id: str, table_id: str) -> Response:
        return Response(self.run(rule_edit.table_rules, table_id))


class RulePreviewView(_RulesBase):
    @extend_schema(
        operation_id="table_rule_preview",
        request=RuleWriteSerializer,
        responses={200: RulePreviewSerializer},
    )
    def post(self, request: Request, workspace_id: str, table_id: str, field_id: str) -> Response:
        body = RuleWriteSerializer(data=request.data)
        body.is_valid(raise_exception=True)
        _doc, rule, words = self.run(rule_edit.build_rule, table_id, field_id, body.data["formula"])
        return Response({"words": words, "kind": rule["kind"]})


class FieldRuleView(_RulesBase):
    @extend_schema(
        operation_id="table_rule_update",
        request=RuleWriteSerializer,
        responses={200: OpenApiTypes.OBJECT},
    )
    def put(self, request: Request, workspace_id: str, table_id: str, field_id: str) -> Response:
        body = RuleWriteSerializer(data=request.data)
        body.is_valid(raise_exception=True)
        self.run(rule_edit.save_rule, request.user, table_id, field_id, body.data["formula"])
        return Response(self.run(rule_edit.table_rules, table_id))

    @extend_schema(operation_id="table_rule_destroy", responses={200: OpenApiTypes.OBJECT})
    def delete(self, request: Request, workspace_id: str, table_id: str, field_id: str) -> Response:
        self.run(rule_edit.remove_rule, request.user, table_id, field_id)
        return Response(self.run(rule_edit.table_rules, table_id))


class RuleConfirmView(_RulesBase):
    @extend_schema(
        operation_id="table_rule_confirm", request=None, responses={200: OpenApiTypes.OBJECT}
    )
    def post(self, request: Request, workspace_id: str, table_id: str, field_id: str) -> Response:
        self.run(rule_edit.confirm_rule, request.user, table_id, field_id)
        return Response(self.run(rule_edit.table_rules, table_id))
