"""django-allauth hooks: send allauth's emails through Syntropy's own sending interface, with
Syntropy's templates, as Celery jobs with retries (Phase 3.5)."""

from allauth.account.adapter import DefaultAccountAdapter
from django.conf import settings

from apps.notifications.email import RenderedEmail, send_email, send_rendered

# allauth template prefix -> (our template, function building our context from allauth's)
_OURS = {
    "account/email/email_confirmation_signup": "verify_email",
    "account/email/email_confirmation": "verify_email",
    "account/email/password_reset_key": "password_reset",
}


class AccountAdapter(DefaultAccountAdapter):
    def send_mail(self, template_prefix: str, email: str, context: dict) -> None:
        user = context.get("user")
        first_name = getattr(user, "first_name", "") if user is not None else ""
        ours = _OURS.get(template_prefix)
        if ours == "verify_email":
            send_email(
                ours,
                email,
                {
                    "first_name": first_name,
                    "verify_url": context["activate_url"],
                    "expiry_days": settings.ACCOUNT_EMAIL_CONFIRMATION_EXPIRE_DAYS,
                },
                user=user,
            )
            return
        if ours == "password_reset":
            send_email(
                ours,
                email,
                {"first_name": first_name, "reset_url": context["password_reset_url"]},
                user=user,
            )
            return
        # Anything else allauth sends (for example "your password was changed") uses its own
        # wording but still goes through our queue, retries and delivery log.
        message = self.render_mail(template_prefix, email, {"email": email, **context})
        html = next(
            (c for c, mime in getattr(message, "alternatives", []) if mime == "text/html"), ""
        )
        send_rendered(
            "allauth:" + template_prefix.rsplit("/", 1)[-1][:50],
            email,
            RenderedEmail(subject=message.subject, text=message.body, html=html or ""),
            user=user if getattr(user, "pk", None) else None,
        )
