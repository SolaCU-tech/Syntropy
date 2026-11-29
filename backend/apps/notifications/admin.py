from django.contrib import admin

from .models import EmailLog


@admin.register(EmailLog)
class EmailLogAdmin(admin.ModelAdmin):
    list_display = ("created_at", "template", "to", "status", "attempts", "provider")
    list_filter = ("status", "template", "provider")
    search_fields = ("to", "provider_message_id")
    readonly_fields = [f.name for f in EmailLog._meta.fields]
