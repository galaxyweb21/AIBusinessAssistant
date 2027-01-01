from django.contrib import admin
from .models import *

# Register your models here.
admin.site.register(StaffProfile)


@admin.register(TwoFactor)
class TwoFactorAdmin(admin.ModelAdmin):
    """A superuser can remove a lost authenticator here (the user then signs in with a password only and can enrol again)."""
    list_display = ("user", "enabled", "enabled_at")
    exclude = ("secret_enc", "recovery_hashes")
    readonly_fields = ("user", "last_step", "enabled_at")
