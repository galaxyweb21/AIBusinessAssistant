import os
from django.utils import timezone
from django.db import models
# from django.contrib.auth.models import AbstractUser

from django.contrib.auth.models import User
from datetime import date, datetime
from business.models import *
from business.views import *
from django.db.models.signals import post_save
from django.dispatch import receiver
import secrets
from django.contrib.contenttypes.models import ContentType
from django.contrib.contenttypes.fields import GenericForeignKey
from django.contrib.contenttypes.fields import GenericRelation


def get_file_path(request, filename):
    original_filename = filename
    nowTime = datetime.datetime.now().strftime('%y%m%d%H:%M:%S')
    filename = "%s%s" % (nowTime, original_filename)
    return os.path.join('uploads/', filename)


class AuditLogQuerySet(models.QuerySet):
    """The activity log is append-only: ordinary code cannot rewrite or erase it."""

    def update(self, **kwargs):
        raise PermissionError("The activity log is append-only; entries cannot be changed.")

    def delete(self):
        raise PermissionError("The activity log is append-only; entries cannot be deleted.")


class AuditLog(models.Model):

    user = models.ForeignKey(User, on_delete=models.SET_NULL, null=True, blank=True)
    action = models.CharField(max_length=100)
    description = models.TextField(blank=True, null=True)
    content_type = models.ForeignKey(ContentType, on_delete=models.CASCADE, null=True, blank=True)
    object_id = models.PositiveIntegerField(null=True, blank=True)
    content_object = GenericForeignKey("content_type", "object_id")
    ip_address = models.GenericIPAddressField(blank=True, null=True)
    created_at = models.DateTimeField(auto_now_add=True)

    objects = AuditLogQuerySet.as_manager()

    class Meta:
        ordering = ['-created_at']
        indexes = [models.Index(fields=["user", "created_at"], name="audit_user_created_idx")]

    def save(self, *args, **kwargs):
        if not self._state.adding:
            raise PermissionError("The activity log is append-only; entries cannot be changed.")
        super().save(*args, **kwargs)

    def delete(self, *args, **kwargs):
        raise PermissionError("The activity log is append-only; entries cannot be deleted.")

    def __str__(self):
        return f"{self.user} - {self.action}"


class StaffProfile(models.Model):
    # FIX #44: renamed from `role` to avoid shadowing a future `role` field.
    ROLE_CHOICES = (
        ("Cashier", "Cashier"),
        ("Sales", "Sales"),
        ("Admin", "Admin"),
        ("Branch Manager", "Branch Manager"),
    )
    staff = models.ForeignKey(User, on_delete=models.CASCADE, null=True)
    business = models.ForeignKey(Business, on_delete=models.CASCADE, null=True)
    address = models.CharField(max_length=100, blank=True, null=True)
    contact = models.CharField(max_length=20, blank=True, null=True)
    role_type = models.CharField(max_length=50, blank=True, null=True, choices=ROLE_CHOICES)
    is_active = models.BooleanField(default=True)
    # (no GenericRelation to AuditLog: it would delete a person's log entries when their profile is deleted)

    def __str__(self):
        # FIX #25: null-safe — first_name/last_name can be blank/None on bulk imports.
        name = f"{(self.staff.first_name or '').strip()} {(self.staff.last_name or '').strip()}".strip()
        return name or self.staff.username or f"Staff #{self.pk}"

    # def save(self, *args, **kwargs):
    #     if not self.pin_code:
    #         self.pin_code = str(secrets.randbelow(9000) + 1000)
    #     super().save(*args, **kwargs)


class TwoFactor(models.Model):
    """Authenticator-app (TOTP) second step for one user. The secret is stored encrypted."""
    user = models.OneToOneField(User, on_delete=models.CASCADE, related_name="two_factor")
    secret_enc = models.TextField()
    enabled = models.BooleanField(default=False)          # False while the user is still scanning the code
    last_step = models.BigIntegerField(default=0)         # newest 30-second step already used (a code works once)
    recovery_hashes = models.JSONField(default=list, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    enabled_at = models.DateTimeField(null=True, blank=True)

    def __str__(self):
        return f"2FA for {self.user} ({'on' if self.enabled else 'pending'})"


class EmailSummary(models.Model):
    """Per-business choice of a daily or weekly sales summary email."""

    FREQUENCIES = (("off", "Off"), ("daily", "Every day"), ("weekly", "Every week"))

    business = models.OneToOneField(Business, on_delete=models.CASCADE, related_name="email_summary")
    frequency = models.CharField(max_length=10, choices=FREQUENCIES, default="off")
    extra_recipients = models.CharField(max_length=500, blank=True, help_text="Other addresses, separated by commas.")
    last_sent_at = models.DateTimeField(null=True, blank=True)
    updated_at = models.DateTimeField(auto_now=True)

    def __str__(self):
        return f"{self.business} - {self.frequency}"


class BackgroundJob(models.Model):
    """A piece of work to do outside the request: it is retried with growing pauses and never lost on a restart."""

    STATUS = (("pending", "Waiting"), ("running", "Running"), ("done", "Done"), ("failed", "Failed"))

    key = models.CharField(max_length=120, unique=True)          # one job per thing to do ("digest:3:daily:2026-12-27")
    kind = models.CharField(max_length=40, db_index=True)
    business = models.ForeignKey(Business, on_delete=models.CASCADE, null=True, blank=True, related_name="+")
    payload_json = models.TextField(default="{}", blank=True)      # plain text so it works on every MySQL/MariaDB version
    status = models.CharField(max_length=10, choices=STATUS, default="pending")
    attempts = models.PositiveSmallIntegerField(default=0)
    run_after = models.DateTimeField(default=timezone.now)
    started_at = models.DateTimeField(null=True, blank=True)
    finished_at = models.DateTimeField(null=True, blank=True)
    result = models.CharField(max_length=300, blank=True)
    last_error = models.CharField(max_length=500, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-created_at", "-id"]
        indexes = [models.Index(fields=["status", "run_after"], name="job_status_after_idx")]

    @property
    def payload(self):
        import json
        try:
            value = json.loads(self.payload_json or "{}")
        except ValueError:
            return {}
        return value if isinstance(value, dict) else {}

    @payload.setter
    def payload(self, value):
        import json
        self.payload_json = json.dumps(value or {})

    def __str__(self):
        return f"{self.kind} ({self.status})"
