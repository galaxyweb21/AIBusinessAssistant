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


class InsufficientStockError(Exception):
    """Raised inside the sales() atomic block to trigger a clean rollback."""
    pass


class CreditLimitError(InsufficientStockError):
    """The sale would take the customer past their credit limit; rolled back like a stock problem."""

def _get_client_ip(request):
    x_forwarded_for = request.META.get("HTTP_X_FORWARDED_FOR")
    if x_forwarded_for:
        return x_forwarded_for.split(",")[0].strip()
    return request.META.get("REMOTE_ADDR")

def _parse_decimal(raw, default="0.00"):
    """Safely parse a decimal from user input, defaulting to `default`."""
    if raw in (None, "", "None"):
        return Decimal(default)
    try:
        return Decimal(str(raw))
    except (InvalidOperation, TypeError, ValueError):
        return Decimal(default)

def _resolve_tax_for_sale(business, tax_id):
    """Return Tax instance matching id & business, or None."""
    if not tax_id:
        return None
    return Tax.objects.filter(id=tax_id, business=business, active=True).first()

def _resolve_discount_for_sale(business, discount_id):
    """Return Discount instance matching id & business & currently valid, or None."""
    if not discount_id:
        return None
    discount = Discount.objects.filter(
        id=discount_id, business=business, active=True
    ).first()
    if discount and discount.is_valid():
        return discount
    return None

# =============================================================
# BARCODE LOOKUP
# =============================================================
@login_required
def barcode_lookup(request):
    business = get_business(request)
    if not business:
        return JsonResponse({"success": False, "message": "No business assigned"}, status=400)

    barcode = (request.GET.get("barcode") or "").strip()
    if not barcode:
        return JsonResponse({"success": False, "message": "No barcode provided"}, status=400)

    product = Inventory.objects.filter(
        business=business, barcode=barcode, status="active"
    ).first()
    if not product:
        return JsonResponse({"success": False, "message": "Product not found"})

    return JsonResponse({
        "success": True,
        "product": {
            "id": product.id,
            "name": product.product_name,
            "price": float(product.selling_price),
            "stock": product.stock_quantity,
            "barcode": product.barcode,
        },
    })
