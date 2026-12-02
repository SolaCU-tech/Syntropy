from django.conf import settings
from django.db import models


class EmailLog(models.Model):
    """One email we tried to send: what, to whom, and what happened to it.

    It deliberately doesn't store the message body, which can hold one-time links
    (verification, password reset).
    """

    class Status(models.TextChoices):
        QUEUED = "queued"
        SENT = "sent"  # handed to the provider
        DELIVERED = "delivered"  # the provider reported delivery
        FAILED = "failed"  # gave up after retries
        BOUNCED = "bounced"
        COMPLAINED = "complained"  # marked as spam by the recipient

    template = models.CharField(max_length=64)
    to = models.EmailField()
    subject = models.CharField(max_length=200)
    status = models.CharField(max_length=16, choices=Status.choices, default=Status.QUEUED)
    provider = models.CharField(max_length=32, blank=True)
    provider_message_id = models.CharField(max_length=128, blank=True, db_index=True)
    attempts = models.PositiveSmallIntegerField(default=0)
    error = models.CharField(max_length=500, blank=True)
    workspace = models.ForeignKey(
        "tenancy.Workspace", on_delete=models.SET_NULL, null=True, blank=True, related_name="+"
    )
    user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="+",
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["-created_at"]
        indexes = [models.Index(fields=["created_at"], name="email_log_created")]

    def __str__(self) -> str:
        return f"{self.template} to {self.to}: {self.status}"
