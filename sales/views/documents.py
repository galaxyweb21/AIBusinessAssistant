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
from AIBusinessAssistant.uilang import document_context, document_language, pdf_safe, translate_html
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


# =============================================================
# RECEIPT
# =============================================================
@login_required
def pos_receipt(request, pk):
    business = get_business(request)
    sale = get_object_or_404(
        Sale.objects.select_related("customer", "tax", "discount").prefetch_related("items", "items__product"),
        id=pk, business=business,
    )
    sale_items = sale.items.all()

    total_items = 0
    total_refunded = 0
    for item in sale_items:
        total_items += item.quantity
        total_refunded += item.refunded_quantity or 0

    if sale.status == "Proforma":
        computed_status = "Proforma"
    elif total_refunded == total_items and total_items > 0:
        computed_status = "Refunded"
    elif total_refunded > 0:
        computed_status = "Partially Refunded"
    elif sale.amount_paid >= sale.total:
        computed_status = "Completed"
    else:
        computed_status = "Pending"

    subtotal = sale.subtotal or Decimal("0.00")
    tax_amount = sale.tax_amount or Decimal("0.00")
    discount_amount = sale.discount_amount or Decimal("0.00")

    return render(request, "sales/receipt.html", {
        "sale": sale,
        "sale_items": sale_items,
        "subtotal": subtotal,
        "tax_amount": tax_amount,
        "discount_amount": discount_amount,
        "computed_status": computed_status,
        "title": "Pro-forma Invoice" if sale.status == "Proforma" else "POS Receipt",
        **document_context(request, business),
    })

@login_required
def proforma_invoice(request, pk):
    business = get_business(request)
    sale = get_object_or_404(
        Sale.objects.select_related("customer", "tax", "discount").prefetch_related("items", "items__product"),
        id=pk, business=business, status="Proforma",
    )
    sale_items = sale.items.all()

    return render(request, "sales/proforma_invoice.html", {
        "sale": sale,
        "sale_items": sale_items,
        "subtotal": sale.subtotal or Decimal("0.00"),
        "tax_amount": sale.tax_amount or Decimal("0.00"),
        "discount_amount": sale.discount_amount or Decimal("0.00"),
        "title": "Pro-forma Invoice",
        **document_context(request, business),
    })

# =============================================================
# SALE DETAIL (for drawer / refund flow)
# =============================================================
@login_required
def sale_detail_api(request, pk):
    business = get_business(request)
    sale = get_object_or_404(
        Sale.objects.select_related("customer").prefetch_related(
            "items__product",
            "refund_set__items__sale_item__product",
        ),
        id=pk, business=business,
    )

    items = []
    for item in sale.items.all():
        remaining_qty = item.quantity - item.refunded_quantity
        items.append({
            "id": item.id,
            "name": item.product.product_name,
            "qty": item.quantity,
            "refunded_qty": item.refunded_quantity,
            "remaining_qty": remaining_qty,
            "can_refund": remaining_qty > 0,
            "is_fully_refunded": remaining_qty == 0,
            "price": float(item.price),
            "total": float(item.total),
        })

    refunds = []
    for refund in sale.refund_set.all().order_by("-created_at"):
        refunds.append({
            "id": refund.id,
            "date": refund.created_at.strftime("%d %b %Y %H:%M"),
            "processed_by": refund.processed_by.username if refund.processed_by else "-",
            "reason": refund.reason or "-",
            "items": [
                {
                    "name": ri.sale_item.product.product_name,
                    "qty": ri.quantity,
                    "unit_price": float(ri.unit_price),
                    "total": float(ri.unit_price * ri.quantity),
                }
                for ri in refund.items.all()
            ],
        })

    return JsonResponse({
        "id": sale.id,
        "receipt": sale.receipt_number,
        "invoice": sale.invoice_number,
        "customer": sale.customer.full_name if sale.customer else "Walk-in Customer",
        "subtotal": float(sale.subtotal),
        "tax_amount": float(sale.tax_amount),
        "discount_amount": float(sale.discount_amount),
        "total": float(sale.total),
        "paid": float(sale.amount_paid),
        "change": float(sale.change),
        "status": sale.status,
        "payment_method": sale.payment_method,
        "date": sale.created_at.strftime("%d %b %Y %H:%M"),
        "refund_date": sale.refund_date.strftime("%d %b %Y %H:%M") if sale.refund_date else None,
        "created_at": sale.created_at.strftime("%d %b %Y %H:%M"),
        "can_refund": sale.can_refund,
        "items": items,
        "refunds": refunds,
        "total_profit": float(sale.total_profit),
    })

# =============================================================
# PDF EXPORTS
# =============================================================
@login_required
def sale_pdf_view(request, sale_id):
    business = get_business(request)
    sale = get_object_or_404(
        Sale.objects.select_related("customer", "tax", "discount").prefetch_related("items", "items__product"),
        id=sale_id, business=business,
    )

    html = translate_html(render_to_string("sales/sale_pdf.html", {"sale": sale}), pdf_safe(document_language(request, business)))
    response = HttpResponse(content_type="application/pdf")
    response["Content-Disposition"] = f'attachment; filename="SALE-{sale.receipt_number}.pdf"'

    pisa_status = pisa.CreatePDF(html, dest=response, encoding="UTF-8")
    if pisa_status.err:
        return HttpResponse("Error generating PDF", status=500)
    return response

@login_required
def sales_report_pdf(request):
    business = get_business(request)
    tab = (request.GET.get("tab") or "all").strip()

    sales_qs = (
        Sale.objects.filter(business=business)
        .select_related("customer")
        .prefetch_related("items")
        .order_by("-created_at")
    )
    if tab == "completed":
        sales_qs = sales_qs.filter(status="Completed")
    elif tab == "refunded":
        sales_qs = sales_qs.filter(status="Refunded")
    else:
        sales_qs = sales_qs.exclude(status="Proforma")

    total_revenue = Decimal("0.00")
    total_profit = Decimal("0.00")
    for sale in sales_qs:
        if sale.status in ("Completed", "Partially Refunded"):
            total_revenue += sale.total
        for item in sale.items.all():
            remaining = item.quantity - item.refunded_quantity
            if remaining > 0:
                total_profit += (item.price - item.cost_price) * remaining

    template = get_template("sales/sales_report_pdf.html")
    html = translate_html(template.render({
        "business": business,
        "sales": sales_qs,
        "tab": tab,
        "total_revenue": total_revenue,
        "total_profit": total_profit,
        "user": request.user,
    }), pdf_safe(document_language(request, business)))

    response = HttpResponse(content_type="application/pdf")
    response["Content-Disposition"] = 'attachment; filename="sales-report.pdf"'
    pisa_status = pisa.CreatePDF(html, dest=response)
    if pisa_status.err:
        return HttpResponse("PDF generation error", status=500)
    return response
