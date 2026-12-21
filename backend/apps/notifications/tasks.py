import logging

from celery import shared_task
from django.conf import settings
from django.core.mail import EmailMultiAlternatives

from .models import EmailLog

logger = logging.getLogger("syntropy.email")

MAX_RETRIES = 5


@shared_task(name="syntropy.email.deliver", bind=True, max_retries=MAX_RETRIES, acks_late=True)
def deliver_email(
    self,
    log_id: int,
    subject: str,
    text: str,
    html: str,
    attachments: list[list[str]] | None = None,
) -> str:
    """Send one queued email. Retries with exponential back-off (30 s, 1, 2, 4, 8 minutes)
    on any sending error, then marks it failed, which also counts towards job alerts."""
    log = EmailLog.objects.filter(pk=log_id).first()
    if log is None:
        logger.warning("Email log missing; nothing to send", extra={"email_id": log_id})
        return "missing"
    if log.status != EmailLog.Status.QUEUED:
        return log.status  # already sent by an earlier attempt (acks_late can redeliver)

    log.attempts += 1
    message = EmailMultiAlternatives(
        subject=subject,
        body=text,
        from_email=settings.DEFAULT_FROM_EMAIL,
        to=[log.to],
    )
    if html:
        message.attach_alternative(html, "text/html")
    for name, content, mime in attachments or []:
        message.attach(name, content, mime)
    try:
        message.send()
    except Exception as exc:
        log.error = f"{type(exc).__name__}: {exc}"[:500]
        if self.request.retries < MAX_RETRIES:
            log.save(update_fields=["attempts", "error", "updated_at"])
            logger.warning(
                "Email send failed; will retry",
                extra={
                    "email_id": log.pk,
                    "attempt": log.attempts,
                    "error_type": type(exc).__name__,
                },
            )
            raise self.retry(exc=exc, countdown=30 * 2**self.request.retries) from exc
        log.status = EmailLog.Status.FAILED
        log.save(update_fields=["attempts", "error", "status", "updated_at"])
        logger.error(
            "Email send failed for good",
            extra={"email_id": log.pk, "attempts": log.attempts, "error_type": type(exc).__name__},
        )
        raise

    status = getattr(message, "anymail_status", None)
    log.provider_message_id = (getattr(status, "message_id", None) or "")[:128]
    log.status = EmailLog.Status.SENT
    log.error = ""
    log.save(update_fields=["attempts", "status", "error", "provider_message_id", "updated_at"])
    logger.info("Email sent", extra={"email_id": log.pk, "template": log.template})
    return log.status
