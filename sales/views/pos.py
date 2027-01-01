"""
sales/views.py — POS, tax, discount, customers, receipts, refunds.

Design notes
============
- Every view resolves the active business via accounts.get_business(request)
  (which handles staff users, superusers, and missing profiles gracefully).
- The POS flow (sales()) is one atomic transaction. Anything that could
  fail mid-loop (stock unavailable, invalid product) raises
  InsufficientStockError to roll back cleanly and re-render with a
  user-friendly message.
- Refunds are proportional: tax_amount and discount_amount on the original
  sale are apportioned to the remaining items, not recomputed from scratch,
  so a partially refunded sale's `total` matches what was actually charged.
"""

import csv
from datetime import timezone as dt_timezone
import io
import json
import logging
import uuid
from dashboard.sales_scope import day_window
from decimal import Decimal, InvalidOperation

from django.conf import settings
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.contrib.contenttypes.models import ContentType
from django.core.paginator import Paginator
from django.db import DatabaseError, IntegrityError, transaction
from django.core.paginator import Paginator
from django.db.models import Q, Sum
from django.http import HttpResponse, JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.template.loader import get_template, render_to_string
from django.utils import timezone
from django.utils.dateparse import parse_datetime
from django.views.decorators.http import require_POST

from xhtml2pdf import pisa

from accounts.get_business import get_business
from accounts.models import AuditLog
from business.models import Business
from catalog.models import Category
from inventory.models import Inventory, InventoryStockHistory, ProductAlias

from sales import charges, debt
from sales.forms import SaleForm, TaxForm, DiscountForm
from sales.models import (
    Sale, SaleItem, Tax, Discount, Customer,
    Refund, RefundItem, SalesMetric,
)
from sales.utils import update_business_metrics
from .common import CreditLimitError, InsufficientStockError, _get_client_ip, _parse_decimal


# =============================================================
# POS — MAIN SALES VIEW
# =============================================================
def sales(request):
    """The till. A sale that was rung up offline is replayed here with ``X-Offline-Sync: 1`` and gets a JSON answer."""
    if request.method == "POST" and request.headers.get("X-Offline-Sync") == "1":
        return _replay_offline_sale(request)
    return _sales_page(request)


def _replay_offline_sale(request):
    """Runs a queued offline sale through exactly the same code as a live one and reports what happened.

    The checkout form's one-time token makes this safe to repeat: a sale that already went through is
    answered as done, never created twice. The sale keeps the time it was really rung up (within 3 days).
    """
    if not request.user.is_authenticated:
        return JsonResponse({"ok": False, "auth": True, "messages": ["Please sign in again to send the saved sales."]}, status=401)
    key = (request.POST.get("pos_token") or "").strip()[:64]
    response = _sales_page(request)
    notes, ok = [], False
    for m in messages.get_messages(request):
        notes.append(str(m))
        ok = ok or m.level in (messages.SUCCESS, messages.INFO)
    # The view reports a failed sale with an error message; a success/info message means it is in.
    document = request.session.pop("pos_open_document", None)
    if ok and key:
        stamp = parse_datetime(request.POST.get("offline_at") or "")
        sale = Sale.objects.filter(idempotency_key=key, business=get_business(request)).first()
        if sale and stamp:
            if timezone.is_naive(stamp):
                stamp = timezone.make_aware(stamp, dt_timezone.utc)
            now = timezone.now()
            if now - timezone.timedelta(days=3) <= stamp <= now:
                Sale.objects.filter(pk=sale.pk).update(created_at=stamp)
    return JsonResponse({"ok": ok, "messages": notes, "document": document, "status": response.status_code})


@login_required
def _sales_page(request):
    business = get_business(request)
    if not business:
        messages.error(request, "No business assigned to your account.")
        return redirect("user-login")

    today = timezone.localdate()

    # -------- KPI tile data (yesterday & today) --------
    today_sales_qs = Sale.objects.filter(
        business=business,
        status__in=["Completed", "Partially Refunded"],
        **day_window(today, today),
    )
    today_orders_count = today_sales_qs.count()
    today_sales_total = (
        today_sales_qs.aggregate(total=Sum("total"))["total"] or Decimal("0.00")
    )


    # -------- Product browser (with optional search + pagination) --------
    search = (request.GET.get("search") or "").strip()
    products_qs = Inventory.objects.filter(business=business).select_related("category").order_by("-id")
    if search:
        products_qs = products_qs.filter(
            Q(product_name__icontains=search) | Q(barcode__icontains=search)
        )
    products_qs = products_qs.distinct()

    paginator = Paginator(products_qs, 12)
    products_page = paginator.get_page(request.GET.get("page", 1))

    # AJAX "load more" returns just the grid fragment.
    if request.headers.get("x-requested-with") == "XMLHttpRequest":
        return JsonResponse({
            "html": render_to_string(
                "sales/partials/product_grid.html",
                {"products": products_page},
                request=request,
            ),
            "has_next": products_page.has_next(),
            "next_page": (
                products_page.next_page_number() if products_page.has_next() else None
            ),
        })

    # -------- Tax / Discount / Category dropdowns --------
    taxes = Tax.objects.filter(business=business, active=True)
    discounts = [
        d for d in Discount.objects.filter(business=business, active=True) if d.is_valid()
    ]
    categories = Category.objects.filter(business=business, is_active=True).order_by("name")

    form = SaleForm()
    form.fields["customer"].queryset = (
        Customer.objects.filter(business=business).order_by("full_name")
    )
    form.fields["tax"].queryset = taxes
    form.fields["discount"].queryset = Discount.objects.filter(
        id__in=[d.id for d in discounts]
    )

    # -------- POST handler --------
    if request.method == "POST":
        form = SaleForm(request.POST)
        form.fields["customer"].queryset = (
            Customer.objects.filter(business=business).order_by("full_name")
        )
        form.fields["tax"].queryset = taxes
        form.fields["discount"].queryset = Discount.objects.filter(
            id__in=[d.id for d in discounts]
        )

        sale_type = request.POST.get("sale_type", "Completed")
        if sale_type not in ("Completed", "Proforma"):
            sale_type = "Completed"

        if not form.is_valid():
            messages.error(request, "Please correct the form errors.")
            return redirect("sales")

        product_ids = request.POST.getlist("product_id")
        quantities = request.POST.getlist("quantity")
        raw_amount_paid = request.POST.get("amount_paid", "0")

        if not product_ids:
            messages.error(request, "Please select at least one product.")
            return redirect("sales")

        key = (request.POST.get("pos_token") or "").strip()[:64] or None
        if key and Sale.objects.filter(idempotency_key=key).exists():
            messages.info(request, "That sale was already processed - it was not repeated.")
            return redirect("sales")

        try:
            with transaction.atomic():
                sale = form.save(commit=False)
                sale.idempotency_key = key
                sale.business = business
                sale.staff = request.user
                sale.status = sale_type
                sale.subtotal = Decimal("0.00")
                sale.tax_amount = Decimal("0.00")
                sale.discount_amount = Decimal("0.00")
                sale.total = Decimal("0.00")
                sale.amount_paid = Decimal("0.00")
                sale.change = Decimal("0.00")
                sale.save()

                subtotal = Decimal("0.00")
                items_created = 0

                for pid, qty_raw in zip(product_ids, quantities):
                    try:
                        qty = int(qty_raw)
                    except (TypeError, ValueError):
                        continue
                    if qty <= 0:
                        continue

                    try:
                        product = Inventory.objects.select_for_update().get(
                            id=pid, business=business
                        )
                    except (Inventory.DoesNotExist, ValueError, TypeError):
                        # A line whose product no longer exists (deleted in another tab, or a tampered form) must not be
                        # dropped silently: the customer would pay for fewer items than they were told.
                        raise InsufficientStockError(
                            "One of the products in the cart is no longer available. Nothing was sold - "
                            "please refresh the page and add the items again."
                        )

                    if product.track_stock and qty > product.stock_quantity:
                        raise InsufficientStockError(
                            f"{product.product_name} only has {product.stock_quantity} in stock."
                        )

                    item_price = Decimal(str(product.selling_price))
                    item_cost = Decimal(str(product.cost_price))
                    item_total = item_price * qty
                    item_profit = (item_price - item_cost) * qty

                    SaleItem.objects.create(
                        sale=sale,
                        product=product,
                        quantity=qty,
                        price=item_price,
                        cost_price=item_cost,
                        total=item_total,
                        profit=item_profit,
                    )

                    # Deduct stock only for Completed sales of tracked products.
                    if sale.status == "Completed" and product.track_stock:
                        previous_stock = product.stock_quantity
                        product.stock_quantity = previous_stock - qty
                        product.save(update_fields=["stock_quantity", "updated_at"])

                        InventoryStockHistory.objects.create(
                            business=business,
                            inventory=product,
                            previous_stock=previous_stock,
                            quantity=-qty,
                            new_stock=product.stock_quantity,
                            action_type="sale",
                            reference_number=f"SALE-{sale.receipt_number}",
                            received_by=request.user,
                            remarks=f"Sale #{sale.receipt_number}",
                        )

                    subtotal += item_total
                    items_created += 1

                if items_created == 0:
                    raise InsufficientStockError("No valid products were selected.")

                # Taxes and discounts: every active tax and running discount unless the cashier ticked otherwise.
                # The engine sets the sale's subtotal, tax, discount and total and keeps each line's share.
                taxes_used, discounts_used = charges.choose(request.POST, business, sale)
                charges.price_sale(sale, taxes_used, discounts_used, business)
                subtotal, tax_amount, discount_amount = sale.subtotal, sale.tax_amount, sale.discount_amount
                grand_total = sale.total

                if sale.status == "Proforma":
                    amount_paid = Decimal("0.00")
                    change = Decimal("0.00")
                else:
                    amount_paid = _parse_decimal(raw_amount_paid)
                    if amount_paid < 0:
                        amount_paid = Decimal("0.00")
                    if amount_paid < grand_total and getattr(settings, "POS_REQUIRE_FULL_PAYMENT", False):
                        raise InsufficientStockError(
                            f"Amount paid ({amount_paid:.2f}) is less than the total ({grand_total:.2f}). "
                            "Enter the full amount, or use a pro-forma invoice for an order that is not paid yet."
                        )
                    change = amount_paid - grand_total if amount_paid > grand_total else Decimal("0.00")
                    if sale.customer_id and amount_paid < grand_total and debt.over_limit(sale.customer, grand_total - amount_paid):
                        raise CreditLimitError(
                            f"{sale.customer.full_name} is limited to {sale.customer.credit_limit:.2f} owed at a time and "
                            f"already owes {debt.balance(sale.customer):.2f}. Take more payment now or raise the limit."
                        )

                sale.subtotal = subtotal
                sale.tax_amount = tax_amount
                sale.discount_amount = discount_amount
                sale.total = grand_total
                sale.amount_paid = amount_paid
                sale.change = change
                sale.save(update_fields=[
                    "subtotal", "tax_amount", "discount_amount",
                    "total", "amount_paid", "change", "tax", "discount", "tax_inclusive",
                ])

                # Audit log INSIDE the atomic block — no orphans on rollback.
                AuditLog.objects.create(
                    user=request.user,
                    action=(
                        "Sale Completed"
                        if sale.status == "Completed"
                        else "Pro-forma Generated"
                    ),
                    description=(
                        f"{request.user.username} "
                        f"{'completed sale' if sale.status == 'Completed' else 'generated pro-forma'} "
                        f"#{(sale.receipt_number if sale.status == 'Completed' else sale.invoice_number)} "
                        f"Total: {sale.total} Items: {items_created}"
                        + (f" - Paid {sale.amount_paid}, OWED {sale.total - sale.amount_paid}"
                           if sale.status == "Completed" and sale.amount_paid < sale.total else "")
                    ),
                    content_type=ContentType.objects.get_for_model(Sale),
                    object_id=sale.id,
                    ip_address=_get_client_ip(request),
                )

                if sale.status == "Completed":
                    update_business_metrics(business, sale)

        except InsufficientStockError as e:
            messages.error(request, str(e))
            return redirect("sales")
        except IntegrityError:
            if key and Sale.objects.filter(idempotency_key=key).exists():      # two identical requests raced: one won
                messages.info(request, "That sale was already processed - it was not repeated.")
                return redirect("sales")
            logging.getLogger(__name__).exception("Sale could not be saved")
            messages.error(request, "Something went wrong while processing this sale. Please try again.")
            return redirect("sales")
        except Exception:
            logging.getLogger(__name__).exception("Sale could not be processed")
            messages.error(
                request,
                "Something went wrong while processing this sale. Please try again.",
            )
            return redirect("sales")

        if sale.status == "Completed":
            messages.success(
                request,
                f"Sale completed successfully. Receipt No: {sale.receipt_number}",
            )
            if sale.amount_paid < sale.total:
                messages.warning(request, f"Note: {sale.total - sale.amount_paid:.2f} is still owed on this sale.")
                if not sale.customer_id:
                    messages.warning(request, "No customer was chosen, so it will not appear under Debtors.")
            # Receipt opens in its own tab (see sales.html); POS page reloads fresh.
            request.session["pos_open_document"] = reverse("pos_receipt", args=[sale.id])
            return redirect("sales")
        else:
            messages.success(
                request,
                f"Pro-forma invoice generated. Invoice No: {sale.invoice_number}",
            )
            request.session["pos_open_document"] = reverse("proforma_invoice", args=[sale.id])
            return redirect("sales")

    # Voice nicknames for every product (not only the 12 on screen): [{"id", "name", "aliases"}]
    # Never let an optional feature take the till down (e.g. migration not yet applied).
    voice_aliases = {}
    try:
        with transaction.atomic():
            for row in ProductAlias.objects.filter(business=business).select_related("product")[:2000]:
                entry = voice_aliases.setdefault(row.product_id, {"id": str(row.product_id), "name": row.product.product_name, "aliases": []})
                entry["aliases"].append(row.alias_key)
    except DatabaseError:
        logging.getLogger(__name__).exception("Voice nicknames unavailable (has `manage.py migrate` been run?)")
        voice_aliases = {}

    return render(request, "sales/sales.html", {
        "pos_token": uuid.uuid4().hex,
        "voice_aliases": list(voice_aliases.values()),
        "open_document_url": request.session.pop("pos_open_document", None),
        "form": form,
        "business": business,
        "products": products_page,
        "search": search,
        "taxes": taxes,
        "discounts": discounts,
        "auto_charges": charges.auto_apply(business),
        "tax_inclusive": charges.mode(business)[0],
        "tax_after_discount": charges.mode(business)[1],
        "categories": categories,
        "title": "Enterprise POS",
        "today_orders_count": today_orders_count,
        "today_sales_total": today_sales_total,
    })

# =============================================================
# QUOTE: what the checkout screen shows before the sale is made
# =============================================================
@login_required
@require_POST
def sales_quote(request):
    """Tax, discount and total for a cart, worked out by the same engine that prices the sale, so the checkout screen
    can never disagree with the receipt (tax-inclusive prices, tax after discount, exempt products, category rules)."""
    business = get_business(request)
    ids, quantities = request.POST.getlist("product_id"), request.POST.getlist("quantity")
    wanted = {}
    for pid, qty in zip(ids, quantities):
        try:
            wanted[int(pid)] = wanted.get(int(pid), 0) + max(0, int(qty))
        except (TypeError, ValueError):
            continue
    products = {p.id: p for p in Inventory.objects.filter(business=business, id__in=list(wanted))}
    lines = [{"total": Decimal(str(products[pid].selling_price)) * qty, "product": products[pid]}
             for pid, qty in wanted.items() if pid in products and qty > 0]
    taxes, discounts = charges.choose(request.POST, business, None)
    result = charges.compute(lines, taxes, discounts, business)

    def rows(kind):
        return [{"name": r["name"], "rate": float(r["percentage"]), "amount": float(r["amount"])}
                for r in result.rows if r["kind"] == kind]
    return JsonResponse({
        "subtotal": float(result.subtotal), "tax": float(result.tax_total), "discount": float(result.discount_total),
        "total": float(result.grand_total), "inclusive": result.inclusive,
        "taxes": rows("tax"), "discounts": rows("discount"),
    })


# =============================================================
# UPDATE SALE (edit existing)
# =============================================================
@login_required
@transaction.atomic
def update_sales(request, pk):
    business = get_business(request)
    sale = get_object_or_404(Sale, id=pk, business=business)
    before = {"tax_id": sale.tax_id, "discount_id": sale.discount_id, "payment": sale.payment_method or "-",
              "total": sale.total, "tax": str(sale.tax or "none"), "discount": str(sale.discount or "none"),
              "tax_ratio": (sale.tax_amount / sale.subtotal) if sale.subtotal else Decimal("0"),
              "discount_ratio": (sale.discount_amount / sale.subtotal) if sale.subtotal else Decimal("0")}
    form = SaleForm(instance=sale)

    if request.method == "POST":
        form = SaleForm(request.POST, instance=sale)
        if form.is_valid():
            instance = form.save(commit=False)
            instance.business = business
            _recalculate_after_edit(instance, before, business)
            instance.save()

            AuditLog.objects.create(
                user=request.user,
                action="Sale Updated",
                description=(
                    f"{request.user.username} updated sale "
                    f"#{instance.receipt_number or instance.invoice_number}. Total {before['total']} -> {instance.total}; "
                    f"tax {before['tax']} -> {instance.tax or 'none'}; discount {before['discount']} -> {instance.discount or 'none'}; "
                    f"payment {before['payment']} -> {instance.payment_method or '-'}"
                ),
                content_type=ContentType.objects.get_for_model(Sale),
                object_id=instance.id,
                ip_address=_get_client_ip(request),
            )
            messages.success(request, "Sale updated successfully.")
            return redirect("view_sales")

    return render(request, "sales/sales.html", {
        "form": form,
        "queryset": sale,
        "business": business,
        "title": "Update Sale",
    })

def _recalculate_after_edit(sale, before, business):
    """Keep the totals in step with an edited tax / discount.

    Worked out again from the items (refunds still taken off). A tax or discount that was *not* changed keeps the rate
    it was sold with - an expired discount must not vanish from an old sale just because it is edited today."""
    chosen_tax, chosen_discount = sale.tax, sale.discount
    if sale.tax_id != before["tax_id"]:
        taxes = [chosen_tax] if chosen_tax and chosen_tax.active else []
    else:
        taxes = charges.existing(sale, "tax")
    if sale.discount_id != before["discount_id"]:
        discounts = [chosen_discount] if chosen_discount and chosen_discount.is_valid() else []
    else:
        discounts = charges.existing(sale, "discount")
    charges.price_sale(sale, taxes, discounts, business, set_links=False)
    sale.tax, sale.discount = chosen_tax, chosen_discount
    if sale.status != "Proforma":
        sale.change = sale.amount_paid - sale.total if sale.amount_paid > sale.total else Decimal("0.00")


# =============================================================
# REFUND
# =============================================================
@login_required
@transaction.atomic
def refund_sale(request, pk):
    business = get_business(request)
    sale = get_object_or_404(Sale, id=pk, business=business)

    if not sale.can_refund:
        messages.error(request, "Refund window has expired for this sale.")
        return redirect("view_sales")

    if request.method != "POST":
        return redirect("view_sales")

    sale_item_ids = request.POST.getlist("items")
    reason = (request.POST.get("reason") or "").strip()

    if not sale_item_ids:
        messages.error(request, "No items selected for refund.")
        return redirect("view_sales")

    sale = Sale.objects.select_for_update().get(pk=sale.pk)       # one refund at a time per sale
    if not sale.can_refund:
        messages.error(request, "This sale can no longer be refunded.")
        return redirect("view_sales")

    refund = Refund.objects.create(
        sale=sale,
        business=business,
        processed_by=request.user,
        reason=reason,
    )

    for sale_item_id in sale_item_ids:
        sale_item = get_object_or_404(SaleItem.objects.select_for_update(), id=sale_item_id, sale=sale)

        raw_qty = request.POST.get(f"qty_{sale_item_id}", "1")
        try:
            qty = int(raw_qty)
        except (TypeError, ValueError):
            qty = 1

        remaining = sale_item.quantity - sale_item.refunded_quantity
        if qty <= 0 or qty > remaining:
            messages.error(
                request,
                f"Invalid refund quantity for {sale_item.product.product_name}.",
            )
            transaction.set_rollback(True)        # nothing from this attempt may stay saved
            return redirect("view_sales")

        # Restore stock
        product = Inventory.objects.select_for_update().get(pk=sale_item.product_id)
        if product.track_stock:
            old_stock = product.stock_quantity
            product.stock_quantity = old_stock + qty
            product.save(update_fields=["stock_quantity", "updated_at"])

            InventoryStockHistory.objects.create(
                business=business,
                inventory=product,
                previous_stock=old_stock,
                quantity=qty,
                new_stock=product.stock_quantity,
                action_type="returned",
                reference_number=f"REFUND-{sale.receipt_number}",
                received_by=request.user,
                remarks=reason or f"Refund against #{sale.receipt_number}",
            )

        sale_item.refunded_quantity += qty
        sale_item.save(update_fields=["refunded_quantity"])

        RefundItem.objects.create(
            refund=refund,
            sale_item=sale_item,
            quantity=qty,
            unit_price=sale_item.price,
        )

    # Recompute what is still sold: each refunded item takes back its own share of the tax and discount.
    charges.apply_refunds(sale)

    total_items = sum(i.quantity for i in sale.items.all())
    total_refunded = sum(i.refunded_quantity for i in sale.items.all())

    if total_refunded == 0:
        sale.status = "Completed"
    elif total_refunded < total_items:
        sale.status = "Partially Refunded"
    else:
        sale.status = "Refunded"
        # Fully refunded → no cash remains with the shop.
        sale.amount_paid = Decimal("0.00")
        sale.change = Decimal("0.00")

    sale.refund_date = timezone.now()
    sale.save(update_fields=[
        "subtotal", "tax_amount", "discount_amount", "total",
        "amount_paid", "change", "status", "refund_date",
    ])

    AuditLog.objects.create(
        user=request.user,
        action="Sale Refunded",
        description=(
            f"{request.user.username} processed refund for sale "
            f"#{sale.receipt_number}. Status: {sale.status}. "
            f"Remaining total: {sale.total}"
            + (f" | Reason: {reason}" if reason else "")
        ),
        content_type=ContentType.objects.get_for_model(Sale),
        object_id=sale.id,
        ip_address=_get_client_ip(request),
    )

    messages.success(request, "Refund processed successfully.")
    return redirect("view_sales")

# =============================================================
# SALES HISTORY
# =============================================================
@login_required
def view_sales(request):
    business = get_business(request)
    tab = (request.GET.get("tab") or "all").strip()
    search = (request.GET.get("search") or "").strip()

    sales_qs = (
        Sale.objects.filter(business=business)
        .select_related("customer")
        .prefetch_related("items", "items__product")
        .order_by("-id")
    )

    if search:
        sales_qs = sales_qs.filter(
            Q(receipt_number__icontains=search)
            | Q(invoice_number__icontains=search)
            | Q(customer__full_name__icontains=search)
        )

    if tab == "completed":
        sales_qs = sales_qs.filter(status="Completed")
    elif tab == "refunded":
        sales_qs = sales_qs.filter(status="Refunded")
    elif tab == "partial":
        sales_qs = sales_qs.filter(status="Partially Refunded")
    elif tab == "proforma":
        sales_qs = sales_qs.filter(status="Proforma")
    else:
        # "all" excludes pro-forma (unpaid / quote documents)
        sales_qs = sales_qs.exclude(status="Proforma")

    total_revenue = Decimal("0.00")
    total_profit = Decimal("0.00")

    for sale in sales_qs:
        remaining_items = 0
        live_profit = Decimal("0.00")
        for item in sale.items.all():
            remaining_qty = item.quantity - item.refunded_quantity
            if remaining_qty > 0:
                remaining_items += remaining_qty
                live_profit += (item.price - item.cost_price) * remaining_qty
        sale.remaining_items = remaining_items
        sale.live_profit = live_profit

        if sale.status in ("Completed", "Partially Refunded"):
            total_revenue += sale.total
            total_profit += live_profit

    paginator = Paginator(sales_qs, 15)
    sales_page = paginator.get_page(request.GET.get("page"))

    return render(request, "sales/view_sales.html", {
        "sales": sales_page,
        "search": search,
        "tab": tab,
        "total_sales": sales_qs.count(),
        "total_revenue": total_revenue,
        "total_profit": total_profit,
        "completed_sales_count": Sale.objects.filter(business=business, status="Completed").count(),
        "refunded_sales_count": Sale.objects.filter(business=business, status="Refunded").count(),
        "partial_refund_sales_count": Sale.objects.filter(business=business, status="Partially Refunded").count(),
        "proforma_sales_count": Sale.objects.filter(business=business, status="Proforma").count(),
        "business": business,
        "title": "Sales History",
    })
