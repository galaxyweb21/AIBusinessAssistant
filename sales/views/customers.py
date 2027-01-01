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


# =============================================================
# CUSTOMERS
# =============================================================
@login_required
def customers(request):
    business = get_business(request)
    search = (request.GET.get("search") or "").strip()

    qs = Customer.objects.filter(business=business).order_by("full_name")
    if search:
        qs = qs.filter(
            Q(full_name__icontains=search)
            | Q(phone__icontains=search)
            | Q(email__icontains=search)
        )

    total_customers = qs.count()
    with_email = qs.exclude(email__isnull=True).exclude(email="").count()
    with_phone = qs.exclude(phone__isnull=True).exclude(phone="").count()

    paginator = Paginator(qs, 15)
    page = paginator.get_page(request.GET.get("page"))

    return render(request, "sales/customers.html", {
        "cust": page,
        "customer_queryset": qs,
        "search": search,
        "business": business,
        "total_customers": total_customers,
        "customers_with_email": with_email,
        "customers_with_phone": with_phone,
        "title": f"{business.name} — Customers" if business else "Customers",
    })

@login_required
@transaction.atomic
def check_or_create_customer(request):
    if request.method != "POST":
        return JsonResponse({"status": "error", "message": "Invalid method"}, status=405)

    business = get_business(request)
    if not business:
        return JsonResponse({"status": "error", "message": "No business"}, status=400)

    name = (request.POST.get("name") or "").strip()
    phone = (request.POST.get("phone") or "").strip()
    email = (request.POST.get("email") or "").strip()

    if not phone and not email:
        return JsonResponse({"status": "error", "message": "Phone or email is required."})

    customer = None
    if phone:
        customer = Customer.objects.filter(business=business, phone=phone).first()
    if not customer and email:
        customer = Customer.objects.filter(business=business, email=email).first()

    if customer:
        return JsonResponse({
            "status": "exists",
            "customer_id": customer.id,
            "customer_name": customer.full_name,
            "message": "Existing customer selected.",
        })

    customer = Customer.objects.create(
        business=business,
        full_name=name or "Walk-in Customer",
        phone=phone,
        email=email,
    )

    AuditLog.objects.create(
        user=request.user,
        action="Customer Created",
        description=(
            f"{request.user.username} created customer "
            f"'{customer.full_name}' (Phone: {customer.phone or 'N/A'})"
        ),
        content_type=ContentType.objects.get_for_model(Customer),
        object_id=customer.id,
        ip_address=_get_client_ip(request),
    )

    return JsonResponse({
        "status": "created",
        "customer_id": customer.id,
        "customer_name": customer.full_name,
        "message": "Customer created successfully.",
    })

@login_required
@transaction.atomic
def update_customer(request, pk):
    business = get_business(request)
    customer = get_object_or_404(Customer, id=pk, business=business)

    if request.method != "POST":
        return redirect("customers")

    full_name = (request.POST.get("full_name") or "").strip()
    phone = (request.POST.get("phone") or "").strip()
    email = (request.POST.get("email") or "").strip()
    address = (request.POST.get("address") or "").strip()

    if not full_name:
        messages.error(request, "Customer name is required.")
        return redirect("customers")

    if phone and Customer.objects.filter(business=business, phone=phone).exclude(id=customer.id).exists():
        messages.error(request, "Phone number already exists.")
        return redirect("customers")

    if email and Customer.objects.filter(business=business, email=email).exclude(id=customer.id).exists():
        messages.error(request, "Email already exists.")
        return redirect("customers")

    customer.full_name = full_name
    customer.phone = phone
    customer.email = email
    customer.address = address
    customer.save()

    AuditLog.objects.create(
        user=request.user,
        action="Customer Updated",
        description=(
            f"{request.user.username} updated customer "
            f"'{customer.full_name}' (ID: {customer.id})"
        ),
        content_type=ContentType.objects.get_for_model(Customer),
        object_id=customer.id,
        ip_address=_get_client_ip(request),
    )

    messages.success(request, "Customer updated successfully.")
    return redirect("customers")

@login_required
@transaction.atomic
def delete_customer(request, pk):
    business = get_business(request)
    customer = get_object_or_404(Customer, id=pk, business=business)

    if Sale.objects.filter(customer=customer).exists():
        messages.error(request, "Cannot delete customer with sales history.")
        return redirect("customers")

    AuditLog.objects.create(
        user=request.user,
        action="Customer Deleted",
        description=(
            f"{request.user.username} deleted customer '{customer.full_name}' "
            f"(Phone: {customer.phone or 'N/A'})"
        ),
        content_type=ContentType.objects.get_for_model(Customer),
        object_id=customer.id,
        ip_address=_get_client_ip(request),
    )
    customer.delete()

    messages.success(request, "Customer deleted successfully.")
    return redirect("customers")

@login_required
def customers_purchase(request, pk):
    business = get_business(request)
    customer = get_object_or_404(Customer, id=pk, business=business)

    tab = (request.GET.get("tab") or "all").strip()
    search = (request.GET.get("search") or "").strip()

    qs = (
        Sale.objects.filter(business=business, customer=customer)
        .select_related("customer")
        .prefetch_related("items", "items__product")
        .order_by("-id")
    )
    if search:
        qs = qs.filter(
            Q(receipt_number__icontains=search)
            | Q(invoice_number__icontains=search)
        )

    if tab == "completed":
        qs = qs.filter(status="Completed")
    elif tab == "refunded":
        qs = qs.filter(status="Refunded")

    total_revenue = Decimal("0.00")
    total_profit = Decimal("0.00")
    total_count = 0
    completed_count = 0
    refunded_count = 0

    for sale in qs:
        remaining_items = 0
        live_profit = Decimal("0.00")
        for item in sale.items.all():
            remaining = item.quantity - item.refunded_quantity
            if remaining > 0:
                remaining_items += remaining
                live_profit += (item.price - item.cost_price) * remaining
        sale.remaining_items = remaining_items
        sale.live_profit = live_profit

        if sale.status == "Refunded":
            refunded_count += 1
            continue
        total_count += 1
        completed_count += 1
        total_revenue += sale.total
        total_profit += live_profit

    paginator = Paginator(qs, 15)
    page = paginator.get_page(request.GET.get("page"))

    return render(request, "sales/customers_purchase.html", {
        "sales": page,
        "customer": customer,
        "search": search,
        "tab": tab,
        "total_sales": total_count,
        "total_revenue": total_revenue,
        "total_profit": total_profit,
        "completed_sales_count": completed_count,
        "refunded_sales_count": refunded_count,
        "business": business,
        "title": f"{customer.full_name} — Purchases",
    })
