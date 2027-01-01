"""Activity log: who did what in this business (sales, refunds, stock, sign-ins)."""
import csv
import datetime
from django.contrib.auth.decorators import login_required
from django.core.paginator import Paginator
from django.db.models import Q
from django.http import HttpResponse, HttpResponseForbidden
from django.shortcuts import render

from accounts.csv_utils import safe_cell
from accounts.get_business import get_business
from accounts.models import AuditLog, StaffProfile
from accounts.rbac import user_may_access


def _date(raw):
    try:
        return datetime.date.fromisoformat((raw or "").strip())
    except ValueError:
        return None


def _filtered(request):
    qs = AuditLog.objects.select_related("user")
    if request.user.is_superuser and not StaffProfile.objects.filter(staff=request.user).exists():
        pass                                   # platform operator without a business: sees everything
    else:
        business = get_business(request)       # tenant isolation: only people who work for this business
        qs = qs.filter(user__staffprofile__business=business).distinct()
    q = (request.GET.get("q") or "").strip()
    start, end = _date(request.GET.get("from")), _date(request.GET.get("to"))
    if start:
        qs = qs.filter(created_at__date__gte=start)
    if end:
        qs = qs.filter(created_at__date__lte=end)
    if q:
        qs = qs.filter(Q(description__icontains=q) | Q(user__username__icontains=q) | Q(action__icontains=q))
    return qs, q


@login_required
def activity_log(request):
    if not user_may_access(request.user, "activity_log"):      # always enforced, whatever RBAC_MODE is
        return HttpResponseForbidden("The activity log is for managers and administrators.")
    qs, q = _filtered(request)
    action = (request.GET.get("action") or "").strip()
    actions = sorted(set(qs.values_list("action", flat=True)))
    if action:
        qs = qs.filter(action=action)
    page = Paginator(qs.order_by("-created_at", "-id"), 50).get_page(request.GET.get("page"))
    return render(request, "accounts/activity_log.html", {"page": page, "q": q, "action": action, "actions": actions,
                                                         "date_from": _date(request.GET.get("from")), "date_to": _date(request.GET.get("to"))})


def _safe(value):
    return safe_cell("" if value is None else str(value))


@login_required
def activity_log_csv(request):
    if not user_may_access(request.user, "activity_log"):
        return HttpResponseForbidden("The activity log is for managers and administrators.")
    qs, _q = _filtered(request)
    action = (request.GET.get("action") or "").strip()
    if action:
        qs = qs.filter(action=action)
    response = HttpResponse(content_type="text/csv; charset=utf-8")
    response["Content-Disposition"] = 'attachment; filename="activity_log.csv"'
    writer = csv.writer(response)
    writer.writerow(["When", "Person", "Action", "Details", "IP address"])
    for row in qs.order_by("-created_at", "-id")[:10000]:
        writer.writerow([row.created_at.strftime("%Y-%m-%d %H:%M:%S"), _safe(row.user.get_username() if row.user else ""),
                         _safe(row.action), _safe(row.description), _safe(row.ip_address)])
    AuditLog.objects.create(user=request.user, action="Export", description="Exported the activity log to CSV")
    return response
