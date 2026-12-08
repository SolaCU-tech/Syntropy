"""AI usage records: tokens and cost of every model call, per workspace and job (spec s.7)."""

from django.db import models


class AIUsage(models.Model):
    workspace = models.ForeignKey(
        "tenancy.Workspace", on_delete=models.CASCADE, related_name="ai_usage"
    )
    job = models.ForeignKey(
        "ingestion.GenerationJob",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="ai_usage",
    )
    purpose = models.CharField(max_length=32)  # "proposal", "qa", ...
    provider = models.CharField(max_length=32)
    model = models.CharField(max_length=100)
    input_tokens = models.PositiveIntegerField(default=0)
    output_tokens = models.PositiveIntegerField(default=0)
    cost_usd = models.DecimalField(max_digits=12, decimal_places=6, default=0)
    latency_ms = models.PositiveIntegerField(default=0)
    succeeded = models.BooleanField(default=True)
    error_code = models.CharField(max_length=64, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-created_at"]
        indexes = [models.Index(fields=["workspace", "created_at"], name="ai_usage_ws_created")]

    def __str__(self) -> str:
        return f"{self.purpose} {self.model}: ${self.cost_usd}"
