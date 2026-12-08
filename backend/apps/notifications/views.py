from django.utils import timezone
from drf_spectacular.utils import extend_schema
from rest_framework import serializers
from rest_framework.request import Request
from rest_framework.response import Response
from rest_framework.views import APIView

from .models import Notification


class NotificationSerializer(serializers.ModelSerializer):
    class Meta:
        model = Notification
        fields = ["id", "kind", "title", "body", "link", "read_at", "created_at"]


class MarkReadSerializer(serializers.Serializer):
    ids = serializers.ListField(child=serializers.IntegerField(), required=False)


class NotificationListView(APIView):
    """The signed-in user's latest in-app notifications."""

    @extend_schema(operation_id="notifications_list", responses=NotificationSerializer(many=True))
    def get(self, request: Request) -> Response:
        items = Notification.objects.filter(user=request.user)[:30]
        return Response(NotificationSerializer(items, many=True).data)


class NotificationReadView(APIView):
    @extend_schema(
        operation_id="notifications_mark_read", request=MarkReadSerializer, responses={204: None}
    )
    def post(self, request: Request) -> Response:
        data = MarkReadSerializer(data=request.data)
        data.is_valid(raise_exception=True)
        unread = Notification.objects.filter(user=request.user, read_at__isnull=True)
        if "ids" in data.validated_data:
            unread = unread.filter(pk__in=data.validated_data["ids"])
        unread.update(read_at=timezone.now())
        return Response(status=204)
