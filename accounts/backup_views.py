"""Backup status page for platform operators (superusers only).

A backup contains *every* business in the database, so this is deliberately not
available to tenant admins: only Django superusers can see, run or download backups.
"""
import os
from datetime import datetime
from functools import wraps
from pathlib import Path

from django.conf import settings
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.http import FileResponse, Http404, HttpResponseForbidden
from django.shortcuts import redirect, render
from django.views.decorators.http import require_POST

from accounts import backup_mail, backup_scheduler, backup_service
from accounts.models import AuditLog
from accounts.utils import get_client_ip


def superuser_required(view):
    @wraps(view)
    @login_required
    def wrapper(request, *args, **kwargs):
        if not request.user.is_superuser:
            return HttpResponseForbidden("Backups are restricted to platform administrators (superusers).")
        return view(request, *args, **kwargs)
    return wrapper


def _audit(request, action, description):
    AuditLog.objects.create(user=request.user, action=action, description=description[:500],
                            ip_address=get_client_ip(request))


def _human(size):
    for unit in ("B", "KB", "MB", "GB"):
        if size < 1024 or unit == "GB":
            return f"{size:.0f} {unit}" if unit == "B" else f"{size:.1f} {unit}"
        size /= 1024


def _ts(value):
    return datetime.fromtimestamp(value) if value else None


@superuser_required
def backup_status(request):
    out_dir = backup_service.backup_dir()
    status = backup_service.read_status(out_dir)
    rows = [{"name": b["name"], "size": _human(b["size"]), "when": _ts(b["mtime"])}
            for b in backup_service.list_backups(out_dir)]
    waiting = []
    for item in backup_mail.pending(out_dir):
        entry = backup_mail._load(item) or {}
        waiting.append({"file": Path(entry.get("file", item.name)).name,
                        "to": ", ".join(entry.get("recipients", [])),
                        "attempts": entry.get("attempts", 0), "error": entry.get("last_error", "")})
    hhmm = backup_scheduler.parse_time(getattr(settings, "BACKUP_AUTO_TIME", "02:00"))
    engine = backup_service.connection.settings_dict["ENGINE"].rsplit(".", 1)[-1]
    context = {
        "rows": rows, "waiting": waiting,
        "last_success": _ts(status.get("last_success_at")),
        "last_attempt": _ts(status.get("last_attempt_at")),
        "last_error": status.get("last_error", ""),
        "last_file": status.get("last_file", ""),
        "last_trigger": status.get("last_trigger", ""),
        "auto_on": getattr(settings, "BACKUP_AUTO", False),
        "auto_time": f"{hhmm[0]:02d}:{hhmm[1]:02d}",
        "email_to": ", ".join(backup_mail.parse_recipients(os.getenv("BACKUP_EMAIL_TO", ""))),
        "email_configured": bool(getattr(settings, "EMAIL_HOST", "")),
        "encrypted": bool(os.getenv("BACKUP_ENCRYPTION_KEY", "").strip()),
        "keep_days": int(os.getenv("BACKUP_KEEP_DAYS", "14")),
        "directory": str(out_dir), "engine": engine,
        "total_size": _human(sum(b["size"] for b in backup_service.list_backups(out_dir))),
        "healthy": bool(status.get("last_success_at")) and not status.get("last_error"),
    }
    return render(request, "accounts/backup_status.html", context)


@superuser_required
@require_POST
def backup_run(request):
    result = backup_service.run_backup(trigger="manual", log=lambda m: None)
    if result.get("busy"):
        messages.warning(request, "A backup is already running. Try again in a moment.")
    elif result["ok"]:
        _audit(request, "backup_run", f"Manual backup created: {result['file']}")
        messages.success(request, f"Backup created: {result['file']}")
    else:
        messages.error(request, f"Backup failed: {result['error']}")
    return redirect("backup_status")


@superuser_required
@require_POST
def backup_retry_email(request):
    out_dir = backup_service.backup_dir()
    if not backup_mail.pending(out_dir):
        messages.info(request, "No emails are waiting.")
    else:
        sent, still = backup_mail.flush(out_dir, key=os.getenv("BACKUP_ENCRYPTION_KEY", "").strip(),
                                        max_mb=int(os.getenv("BACKUP_EMAIL_MAX_MB", "20")))
        if sent:
            messages.success(request, "Backup email sent.")
        else:
            messages.warning(request, "Still waiting for a connection to the mail server; it will retry automatically.")
    return redirect("backup_status")


@superuser_required
def backup_download(request, name):
    path = backup_service.safe_backup_path(backup_service.backup_dir(), name)
    if path is None:
        raise Http404("Backup not found")
    _audit(request, "backup_download", f"Downloaded backup {name}")
    return FileResponse(open(path, "rb"), as_attachment=True, filename=name)
