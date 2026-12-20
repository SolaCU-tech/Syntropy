from drf_spectacular.utils import extend_schema_field
from rest_framework import serializers

from .models import AuditEvent


class ActorSerializer(serializers.Serializer):
    id = serializers.IntegerField()
    name = serializers.CharField()


class AuditEventSerializer(serializers.ModelSerializer):
    actor = serializers.SerializerMethodField()

    class Meta:
        model = AuditEvent
        fields = ["id", "kind", "summary", "actor", "table_id", "record_id", "data", "created_at"]
        read_only_fields = fields

    @extend_schema_field(ActorSerializer(allow_null=True))
    def get_actor(self, event: AuditEvent) -> dict | None:
        user = event.actor
        if user is None:
            return None
        return {"id": user.pk, "name": user.get_full_name() or user.get_username()}


class AuditPageSerializer(serializers.Serializer):
    count = serializers.IntegerField()
    next = serializers.CharField(allow_null=True)
    previous = serializers.CharField(allow_null=True)
    results = AuditEventSerializer(many=True)
