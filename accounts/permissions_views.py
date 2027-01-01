"""Permissions check (Admin only): is it safe to switch from audit to enforce?"""
from django.contrib.auth.decorators import login_required
from django.contrib import messages
from django.shortcuts import redirect, render

from accounts.get_business import get_business
from accounts.rbac import user_may_access
from accounts.rbac_readiness import build


@login_required
def permissions_check(request):
    if not user_may_access(request.user, "permissions_check"):      # always enforced, whatever RBAC_MODE is
        messages.error(request, "You do not have permission to access that page.")
        return redirect("index")
    business = get_business(request)
    try:
        days = min(90, max(1, int(request.GET.get("days", 30))))
    except ValueError:
        days = 30
    return render(request, "accounts/permissions_check.html", {"business": business, **build(business, days)})
