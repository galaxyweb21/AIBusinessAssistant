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
import io
import json
import uuid
from decimal import Decimal, InvalidOperation

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.contrib.contenttypes.models import ContentType
from django.core.paginator import Paginator
from django.db import transaction
from django.core.paginator import Paginator
from django.db.models import Q, Sum
from django.http import HttpResponse, JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.template.loader import get_template, render_to_string
from django.utils import timezone
from django.views.decorators.http import require_POST

from xhtml2pdf import pisa

from accounts.get_business import get_business
from accounts.models import AuditLog
from business.models import Business
from catalog.models import Category
from inventory.models import Inventory, InventoryStockHistory

from sales.forms import SaleForm, TaxForm, DiscountForm
from sales.models import (
    Sale, SaleItem, Tax, Discount, Customer,
    Refund, RefundItem, SalesMetric,
)
from sales.utils import update_business_metrics
from .common import _get_client_ip


def _scoped(form, business):
    """A tax or discount can only be limited to this business's own categories."""
    form.fields["categories"].queryset = Category.objects.filter(business=business).order_by("name")
    return form


# =============================================================
# TAX
# =============================================================
@login_required
def tax_list(request):
    business = get_business(request)
    search = (request.GET.get("search") or "").strip()

    tax_qs = Tax.objects.filter(business=business)
    if search:
        tax_qs = tax_qs.filter(name__icontains=search)

    tax_qs = tax_qs.order_by("name")
    page_obj = Paginator(tax_qs, 12).get_page(request.GET.get("page"))
    return render(request, "sales/tax_list.html", {
        "tax": page_obj,
        "page_obj": page_obj,
        "business": business,
        "search": search,
        "title": "Taxes",
    })

@login_required
@transaction.atomic
def tax(request):
    business = get_business(request)
    form = _scoped(TaxForm(), business)

    if request.method == "POST":
        form = _scoped(TaxForm(request.POST), business)
        if form.is_valid():
            instance = form.save(commit=False)
            instance.business = business
            instance.save()
            form.save_m2m()

            AuditLog.objects.create(
                user=request.user,
                action="Add Tax",
                description=f"Added tax '{instance.name}' ({instance.tax_percentage}%).",
                content_type=ContentType.objects.get_for_model(Tax),
                object_id=instance.id,
                ip_address=_get_client_ip(request),
            )
            messages.success(request, "Tax saved successfully.")
            return redirect("tax_list")

    return render(request, "sales/tax.html", {
        "business": business,
        "form": form,
        "title": "Add Tax",
    })

@login_required
@transaction.atomic
def update_tax(request, pk):
    business = get_business(request)
    tax_obj = get_object_or_404(Tax, id=pk, business=business)
    old_name, old_rate = tax_obj.name, tax_obj.tax_percentage
    form = _scoped(TaxForm(instance=tax_obj), business)

    if request.method == "POST":
        form = _scoped(TaxForm(request.POST, instance=tax_obj), business)
        if form.is_valid():
            instance = form.save()

            AuditLog.objects.create(
                user=request.user,
                action="Update Tax",
                description=f"Updated tax '{instance.name}': {old_rate}% -> {instance.tax_percentage}%" + (f" (was named '{old_name}')." if old_name != instance.name else "."),
                content_type=ContentType.objects.get_for_model(Tax),
                object_id=instance.id,
                ip_address=_get_client_ip(request),
            )
            messages.success(request, "Tax updated successfully.")
            return redirect("tax_list")

    return render(request, "sales/tax.html", {
        "business": business,
        "form": form,
        "title": f"Update Tax — {tax_obj.name}",
    })

@login_required
@transaction.atomic
def delete_tax(request, pk):
    business = get_business(request)
    tax_obj = get_object_or_404(Tax, id=pk, business=business)

    AuditLog.objects.create(
        user=request.user,
        action="Delete Tax",
        description=f"Deleted tax '{tax_obj.name}' ({tax_obj.tax_percentage}%).",
        content_type=ContentType.objects.get_for_model(Tax),
        object_id=tax_obj.id,
        ip_address=_get_client_ip(request),
    )
    tax_obj.delete()

    messages.success(request, "Tax deleted successfully.")
    return redirect("tax_list")

# =============================================================
# DISCOUNTS
# =============================================================
@login_required
def discount_list(request):
    business = get_business(request)
    search = (request.GET.get("search") or "").strip()

    discounts = Discount.objects.filter(business=business)
    if search:
        discounts = discounts.filter(name__icontains=search)

    discounts = discounts.order_by("name")
    page_obj = Paginator(discounts, 12).get_page(request.GET.get("page"))
    return render(request, "sales/discount_list.html", {
        "discounts": page_obj,
        "page_obj": page_obj,
        "business": business,
        "search": search,
        "title": "Discounts",
    })

@login_required
@transaction.atomic
def discount(request):
    business = get_business(request)
    form = _scoped(DiscountForm(), business)

    if request.method == "POST":
        form = _scoped(DiscountForm(request.POST), business)
        if form.is_valid():
            instance = form.save(commit=False)
            instance.business = business
            instance.save()
            form.save_m2m()

            AuditLog.objects.create(
                user=request.user,
                action="Add Discount",
                description=f"Added discount '{instance.name}' ({instance.percentage}%).",
                content_type=ContentType.objects.get_for_model(Discount),
                object_id=instance.id,
                ip_address=_get_client_ip(request),
            )
            messages.success(request, "Discount created successfully.")
            return redirect("discount_list")

    return render(request, "sales/discount.html", {
        "form": form,
        "business": business,
        "title": "Add Discount",
    })

@login_required
@transaction.atomic
def update_discount(request, pk):
    business = get_business(request)
    discount_obj = get_object_or_404(Discount, pk=pk, business=business)
    old_name, old_rate = discount_obj.name, discount_obj.percentage
    form = _scoped(DiscountForm(instance=discount_obj), business)

    if request.method == "POST":
        form = _scoped(DiscountForm(request.POST, instance=discount_obj), business)
        if form.is_valid():
            instance = form.save()

            AuditLog.objects.create(
                user=request.user,
                action="Update Discount",
                description=f"Updated discount '{instance.name}': {old_rate}% -> {instance.percentage}%" + (f" (was named '{old_name}')." if old_name != instance.name else "."),
                content_type=ContentType.objects.get_for_model(Discount),
                object_id=instance.id,
                ip_address=_get_client_ip(request),
            )
            messages.success(request, "Discount updated successfully.")
            return redirect("discount_list")

    return render(request, "sales/discount.html", {
        "form": form,
        "business": business,
        "title": f"Update — {discount_obj.name}",
    })

@login_required
@transaction.atomic
def delete_discount(request, pk):
    business = get_business(request)
    discount_obj = get_object_or_404(Discount, pk=pk, business=business)

    AuditLog.objects.create(
        user=request.user,
        action="Delete Discount",
        description=f"Deleted discount '{discount_obj.name}'.",
        content_type=ContentType.objects.get_for_model(Discount),
        object_id=discount_obj.id,
        ip_address=_get_client_ip(request),
    )
    discount_obj.delete()

    messages.success(request, "Discount deleted successfully.")
    return redirect("discount_list")
