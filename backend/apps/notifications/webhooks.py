"""Bounce and complaint reports from the email provider (Resend, through django-anymail's
tracking webhook at ``/anymail/resend/tracking/``)."""

import logging

from anymail.signals import tracking
from django.dispatch import receiver

from .models import EmailLog

logger = logging.getLogger("syntropy.email")

_STATUS = {
    "delivered": EmailLog.Status.DELIVERED,
    "bounced": EmailLog.Status.BOUNCED,
    "rejected": EmailLog.Status.BOUNCED,
    "complained": EmailLog.Status.COMPLAINED,
    "failed": EmailLog.Status.FAILED,
}


@receiver(tracking)
def handle_tracking(sender, event, esp_name, **kwargs) -> None:
    status = _STATUS.get(event.event_type)
    if status is None or not event.message_id:
        return
    updated = EmailLog.objects.filter(provider_message_id=event.message_id).update(status=status)
    level = logging.INFO if status == EmailLog.Status.DELIVERED else logging.WARNING
    logger.log(
        level,
        "Email %s",
        status,
        extra={"provider": esp_name, "provider_message_id": event.message_id, "matched": updated},
    )
