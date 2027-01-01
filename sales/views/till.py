"""End-of-day till closing: count first, then see how it compares."""
import csv
from decimal import Decimal, InvalidOperation

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.paginator import Paginator
from django.db import IntegrityError, transaction
from django.http import HttpResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone

from accounts.audit import record as audit_record
from accounts.csv_utils import safe_cell
from accounts.get_business import get_business
from accounts.rbac import MANAGEMENT, Access

from ..models import TillClosing, TillClosingLine
from ..till import METHODS, expected_by_method, period_start_for

MAX_AMOUNT = Decimal("100000000")


def _is_management(user):
    access = Access(user)
    return access.superuser or bool(access.active_roles & MANAGEMENT) or not access.has_profile


def _money(raw):
    raw = (raw or "").strip().replace(",", "")
    if raw == "":
        return Decimal("0.00")
    value = Decimal(raw)
    if not value.is_finite() or value < 0 or value > MAX_AMOUNT:
        raise InvalidOperation(raw)
    return value.quantize(Decimal("0.01"))


def _next_reference(business):
    day = timezone.localdate().strftime("%Y%m%d")
    n = TillClosing.objects.filter(business=business, reference__startswith=f"TC-{day}-").count() + 1
    while TillClosing.objects.filter(business=business, reference=f"TC-{day}-{n:03d}").exists():
        n += 1
    return f"TC-{day}-{n:03d}"


@login_required
def till_close(request):
    business = get_business(request)
    start = period_start_for(business)
    if request.method == "POST":
        try:
            counted = {m: _money(request.POST.get(f"counted_{m}")) for m in METHODS}
        except (InvalidOperation, ValueError):
            messages.error(request, "Enter each counted amount as a number, 0 or more.")
            return redirect("till_close")
        end = timezone.now()
        for attempt in range(3):
            try:
                with transaction.atomic():
                    start = period_start_for(business)
                    expected = expected_by_method(business, start, end)
                    closing = TillClosing.objects.create(
                        business=business, reference=_next_reference(business), period_start=start, period_end=end,
                        closed_by=request.user, notes=(request.POST.get("notes") or "")[:300].strip(),
                    )
                    total_e = total_c = Decimal("0.00")
                    for method in METHODS:
                        n, exp = expected[method]
                        TillClosingLine.objects.create(closing=closing, method=method, sales_count=n, expected=exp,
                                                       counted=counted[method], difference=counted[method] - exp)
                        total_e += exp
                        total_c += counted[method]
                    closing.total_expected, closing.total_counted = total_e, total_c
                    closing.total_difference = total_c - total_e
                    closing.save(update_fields=["total_expected", "total_counted", "total_difference"])
                    diff = closing.total_difference
                    verdict = "balanced" if diff == 0 else (f"OVER by {diff}" if diff > 0 else f"SHORT by {-diff}")
                    audit_record(request, "Till Closed",
                                 f"{request.user.username} closed the till ({closing.reference}): expected {total_e}, counted {total_c} - {verdict}.",
                                 closing)
                break
            except IntegrityError:
                continue
        else:
            messages.error(request, "Could not save the close just now. Please try again.")
            return redirect("till_close")
        messages.success(request, f"Till closed ({closing.reference}).")
        return redirect("till_closing_detail", pk=closing.pk)

    since = timezone.localtime(start)
    # Blind count: expected amounts are not shown until the count is entered.
    return render(request, "sales/till_close.html", {"business": business, "methods": METHODS, "since": since,
                                                     "is_management": _is_management(request.user)})


@login_required
def till_closing_detail(request, pk):
    business = get_business(request)
    closing = get_object_or_404(TillClosing.objects.select_related("closed_by"), pk=pk, business=business)
    if closing.closed_by_id != request.user.id and not _is_management(request.user):
        messages.error(request, "You can only open your own till closes.")
        return redirect("till_close")
    return render(request, "sales/till_closing_detail.html", {"business": business, "closing": closing,
                                                               "lines": closing.lines.all(), "is_management": _is_management(request.user)})


@login_required
def till_closing_list(request):
    business = get_business(request)
    page = Paginator(TillClosing.objects.filter(business=business).select_related("closed_by"), 25).get_page(request.GET.get("page"))
    return render(request, "sales/till_closing_list.html", {"business": business, "page": page})


@login_required
def till_closing_csv(request, pk):
    business = get_business(request)
    closing = get_object_or_404(TillClosing, pk=pk, business=business)
    response = HttpResponse(content_type="text/csv")
    response["Content-Disposition"] = f'attachment; filename="{closing.reference}.csv"'
    w = csv.writer(response)
    w.writerow(["Reference", closing.reference])
    w.writerow(["Period", timezone.localtime(closing.period_start).strftime("%Y-%m-%d %H:%M"), timezone.localtime(closing.period_end).strftime("%Y-%m-%d %H:%M")])
    w.writerow(["Closed by", safe_cell(closing.closed_by.username if closing.closed_by else "")])
    w.writerow(["Note", safe_cell(closing.notes)])
    w.writerow([])
    w.writerow(["Method", "Sales", "Expected", "Counted", "Difference"])
    for l in closing.lines.all():
        w.writerow([l.method, l.sales_count, l.expected, l.counted, l.difference])
    w.writerow(["Total", "", closing.total_expected, closing.total_counted, closing.total_difference])
    return response
