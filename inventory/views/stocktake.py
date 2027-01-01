"""Stock take: count what is on the shelves, compare it with the system, and adjust with a record of why.

The system's figure is snapshotted when the count starts. Sales that happen while people are counting are kept:
the adjustment is (counted - expected) applied to the stock *now*, never "set stock to what was counted".
"""
import csv

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.paginator import Paginator
from django.db import IntegrityError, transaction
from django.http import HttpResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.views.decorators.http import require_POST

from accounts.audit import record as audit_record
from accounts.csv_utils import safe_cell
from accounts.get_business import get_business
from catalog.models import Category
from dashboard.services.alerts import generate_business_alerts
from inventory.models import Inventory, InventoryStockHistory, StockTake, StockTakeLine


def _next_reference(business):
    day = timezone.localdate().strftime("%Y%m%d")
    n = StockTake.objects.filter(business=business, reference__startswith=f"ST-{day}-").count() + 1
    while StockTake.objects.filter(business=business, reference=f"ST-{day}-{n:03d}").exists():
        n += 1
    return f"ST-{day}-{n:03d}"


def _parse_count(raw):
    """'' -> None (not counted); '12' -> 12; anything else -> ValueError."""
    raw = (raw or "").strip()
    if raw == "":
        return None
    value = int(raw)
    if value < 0 or value > 10_000_000:
        raise ValueError(raw)
    return value


@login_required
def stocktake_list(request):
    business = get_business(request)
    if request.method == "POST":
        category = None
        if request.POST.get("category"):
            category = get_object_or_404(Category, pk=request.POST["category"], business=business)
        products = Inventory.objects.filter(business=business, track_stock=True)
        if category:
            products = products.filter(category=category)
        products = list(products.order_by("product_name"))
        if not products:
            messages.error(request, "There are no stock-tracked products to count" + (" in that category." if category else "."))
            return redirect("stocktake_list")
        try:
            with transaction.atomic():
                take = StockTake.objects.create(
                    business=business, reference=_next_reference(business), category=category,
                    notes=(request.POST.get("notes") or "").strip()[:300], created_by=request.user)
                StockTakeLine.objects.bulk_create([
                    StockTakeLine(stock_take=take, product=p, expected=p.stock_quantity, unit_cost=p.cost_price) for p in products])
                audit_record(request, "Stock Take Started",
                             f"{request.user.username} started stock take {take.reference} ({len(products)} products"
                             + (f", category '{category.name}'" if category else "") + ").", take)
        except IntegrityError:
            messages.error(request, "Could not start the stock take. Please try again.")
            return redirect("stocktake_list")
        messages.success(request, f"Stock take {take.reference} started. Count the shelves and enter what you find.")
        return redirect("stocktake_count", pk=take.pk)

    takes = StockTake.objects.filter(business=business).select_related("category", "created_by")
    page = Paginator(takes, 20).get_page(request.GET.get("page"))
    return render(request, "inventory/stocktake/list.html", {
        "business": business, "page_obj": page, "takes": page.object_list,
        "categories": Category.objects.filter(business=business).order_by("name")})


def _get_take(request, pk):
    business = get_business(request)
    return business, get_object_or_404(StockTake.objects.select_related("category"), pk=pk, business=business)


@login_required
def stocktake_count(request, pk):
    business, take = _get_take(request, pk)
    if take.status != "counting":
        return redirect("stocktake_review", pk=take.pk)
    lines = list(take.lines.select_related("product"))
    if request.method == "POST":
        errors, changed = [], []
        by_id = {l.pk: l for l in lines}
        for key, raw in request.POST.items():
            if not key.startswith("count_"):
                continue
            line = by_id.get(int(key[6:])) if key[6:].isdigit() else None
            if line is None:
                continue
            try:
                value = _parse_count(raw)
            except ValueError:
                errors.append(line.product.product_name)
                continue
            if value != line.counted:
                line.counted = value
                changed.append(line)
        if errors:
            messages.error(request, "Counts must be whole numbers, 0 or more. Check: " + ", ".join(errors[:5]) + ("…" if len(errors) > 5 else ""))
        else:
            StockTakeLine.objects.bulk_update(changed, ["counted"])
            if request.POST.get("action") == "review":
                return redirect("stocktake_review", pk=take.pk)
            messages.success(request, f"Saved ({len(changed)} change{'s' if len(changed) != 1 else ''}).")
            return redirect("stocktake_count", pk=take.pk)
        for line in lines:          # show what was typed, even though it was not saved
            raw = request.POST.get(f"count_{line.pk}")
            if raw is not None:
                line.typed = raw
    counted = sum(1 for l in lines if l.counted is not None)
    return render(request, "inventory/stocktake/count.html", {
        "business": business, "take": take, "lines": lines, "counted": counted, "total": len(lines)})


@login_required
def stocktake_review(request, pk):
    business, take = _get_take(request, pk)
    if request.method == "POST":
        if take.status != "counting":
            messages.error(request, "This stock take is already closed.")
            return redirect("stocktake_review", pk=take.pk)
        return _apply(request, business, take)
    lines = list(take.lines.select_related("product"))
    counted = [l for l in lines if l.counted is not None]
    diffs = [l for l in counted if l.variance != 0]
    surplus = sum(l.variance_value for l in diffs if l.variance > 0)
    shortage = sum(l.variance_value for l in diffs if l.variance < 0)
    return render(request, "inventory/stocktake/review.html", {
        "business": business, "take": take, "diffs": diffs, "matching": len(counted) - len(diffs),
        "uncounted": len(lines) - len(counted), "total": len(lines),
        "units_over": sum(l.variance for l in diffs if l.variance > 0), "units_short": -sum(l.variance for l in diffs if l.variance < 0),
        "value_over": surplus, "value_short": -shortage, "net_value": surplus + shortage})


def _apply(request, business, take):
    applied = []
    with transaction.atomic():
        take = StockTake.objects.select_for_update().get(pk=take.pk)
        if take.status != "counting":
            messages.error(request, "This stock take is already closed.")
            return redirect("stocktake_review", pk=take.pk)
        lines = list(take.lines.filter(counted__isnull=False).select_related("product"))
        locked = {p.pk: p for p in Inventory.objects.select_for_update().filter(pk__in=[l.product_id for l in lines])}
        for line in lines:
            product = locked[line.product_id]
            delta = line.counted - line.expected
            if delta == 0:
                line.stock_before = line.stock_after = product.stock_quantity
                line.save(update_fields=["stock_before", "stock_after"])
                continue
            before = product.stock_quantity
            after = max(0, before + delta)         # sales made during the count are kept; stock never goes below zero
            product.stock_quantity = after
            product.save(update_fields=["stock_quantity", "updated_at"])
            line.stock_before, line.stock_after = before, after
            line.save(update_fields=["stock_before", "stock_after"])
            InventoryStockHistory.objects.create(
                business=business, inventory=product, previous_stock=before, quantity=after - before, new_stock=after,
                action_type="adjustment", received_by=request.user, reference_number=take.reference,
                note=f"Stock take {take.reference}: counted {line.counted}, system expected {line.expected}"
                     + (f" (stock now {before}, so {after - before:+d} applied)" if before != line.expected else ""))
            applied.append(line)
        take.status, take.completed_by, take.completed_at = "completed", request.user, timezone.now()
        take.save(update_fields=["status", "completed_by", "completed_at"])
        net = sum((l.variance_value for l in applied), 0)
        worst = sorted(applied, key=lambda l: abs(l.variance_value), reverse=True)[:5]
        audit_record(request, "Stock Take Completed",
                     f"{request.user.username} completed stock take {take.reference}: {len(lines)} counted, {len(applied)} adjusted, "
                     f"net value {net:+.2f}." + (" Largest: " + "; ".join(f"{l.product.product_name} {l.variance:+d}" for l in worst) if worst else ""), take)
    generate_business_alerts(business)
    messages.success(request, f"Stock take {take.reference} completed: {len(applied)} product{'s' if len(applied) != 1 else ''} adjusted.")
    return redirect("stocktake_review", pk=take.pk)


@require_POST
@login_required
def stocktake_cancel(request, pk):
    business, take = _get_take(request, pk)
    if take.status == "counting":
        with transaction.atomic():
            take.status = "cancelled"
            take.save(update_fields=["status"])
            audit_record(request, "Stock Take Cancelled", f"{request.user.username} cancelled stock take {take.reference}; no stock was changed.", take)
        messages.success(request, f"Stock take {take.reference} cancelled. No stock was changed.")
    return redirect("stocktake_list")


@login_required
def stocktake_csv(request, pk):
    business, take = _get_take(request, pk)
    response = HttpResponse(content_type="text/csv")
    response["Content-Disposition"] = f'attachment; filename="{take.reference}.csv"'
    w = csv.writer(response)
    w.writerow(["Product", "SKU", "Expected", "Counted", "Difference", "Unit cost", "Value difference", "Stock before", "Stock after"])
    for l in take.lines.select_related("product"):
        w.writerow([safe_cell(l.product.product_name), safe_cell(l.product.sku), l.expected, "" if l.counted is None else l.counted,
                    "" if l.variance is None else l.variance, l.unit_cost, "" if l.variance_value is None else l.variance_value,
                    "" if l.stock_before is None else l.stock_before, "" if l.stock_after is None else l.stock_after])
    return response
