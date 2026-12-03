from django.contrib import admin, messages

from . import services
from .models import OutboundEmail


@admin.register(OutboundEmail)
class OutboundEmailAdmin(admin.ModelAdmin):
    list_display = ["created_at", "kind", "to_email", "status", "attempts", "sent_at"]
    list_filter = ["status", "kind"]
    search_fields = ["to_email", "subject", "dedupe_key"]
    readonly_fields = [f.name for f in OutboundEmail._meta.fields]
    actions = ["resend"]

    def has_add_permission(self, request):
        return False

    @admin.action(description="Tentar enviar de novo")
    def resend(self, request, queryset):
        ok = 0
        for email in queryset.filter(retryable=True).exclude(status=OutboundEmail.Status.SENT):
            email.status = OutboundEmail.Status.PENDING
            ok += services.send(email)
        self.message_user(request, f"{ok} e-mail(s) enviados.", messages.INFO)
