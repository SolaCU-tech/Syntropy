from django.db import connection
from django.http import HttpResponse, JsonResponse
from drf_spectacular.utils import extend_schema, inline_serializer
from rest_framework import serializers
from rest_framework.permissions import AllowAny
from rest_framework.request import Request
from rest_framework.response import Response
from rest_framework.views import APIView


class HealthView(APIView):
    """Liveness check: the API is up and can reach PostgreSQL."""

    permission_classes = [AllowAny]
    authentication_classes: list = []

    @extend_schema(
        operation_id="health_check",
        responses=inline_serializer(
            name="Health",
            fields={
                "status": serializers.ChoiceField(choices=["ok", "degraded"]),
                "database": serializers.ChoiceField(choices=["ok", "unavailable"]),
            },
        ),
    )
    def get(self, request: Request) -> Response:
        try:
            with connection.cursor() as cursor:
                cursor.execute("SELECT 1")
            database = "ok"
        except Exception:
            database = "unavailable"
        status = "ok" if database == "ok" else "degraded"
        return Response(
            {"status": status, "database": database}, status=200 if status == "ok" else 503
        )


class ReadinessView(APIView):
    """Readiness: PostgreSQL, Redis and the background workers (via the heartbeat job).

    Returns 503 only when the database is down, since the API can't serve anything then;
    Redis or workers being down shows as "degraded" with a 200, so a load balancer keeps
    sending traffic while the problem is visible to monitoring.
    """

    permission_classes = [AllowAny]
    authentication_classes: list = []

    @extend_schema(
        operation_id="health_ready",
        responses=inline_serializer(
            name="Readiness",
            fields={
                "status": serializers.ChoiceField(choices=["ok", "degraded"]),
                "database": serializers.ChoiceField(choices=["ok", "unavailable"]),
                "redis": serializers.ChoiceField(choices=["ok", "unavailable"]),
                "workers": serializers.ChoiceField(choices=["ok", "stale", "unknown"]),
                "last_heartbeat_seconds_ago": serializers.IntegerField(allow_null=True),
            },
        ),
    )
    def get(self, request: Request) -> Response:
        from apps.ops.health import readiness

        body = readiness()
        return Response(body, status=503 if body["database"] != "ok" else 200)


def csrf_failure(request, reason: str = "") -> JsonResponse:
    """Django's CSRF rejections in the API's error shape, so the app can show them plainly."""
    return JsonResponse(
        {
            "code": "csrf_failed",
            "message": "Your session expired. Reload the page and try again.",
        },
        status=403,
    )


def spa_index(request) -> HttpResponse:
    """The React app's index.html for its own routes (production; FRONTEND_DIST is set).
    Never cached, so a new release is picked up on the next visit."""
    from pathlib import Path

    from django.conf import settings
    from django.views.decorators.cache import never_cache

    index = Path(settings.FRONTEND_DIST or "/nonexistent") / "index.html"
    if not settings.FRONTEND_DIST or not index.is_file():
        return HttpResponse("The app hasn't been built.", status=404, content_type="text/plain")
    response = HttpResponse(index.read_bytes(), content_type="text/html; charset=utf-8")
    return never_cache(lambda _request: response)(request)
