from django.shortcuts import render, redirect, get_object_or_404
from AIBusinessAssistant.uilang import document_language, pdf_safe, translate_html
from django.contrib import messages
from django.db import transaction
from django.contrib.auth.models import User

from business.models import Business
from inventory.models import *
from inventory.forms import *
from sales.models import *
from collections import OrderedDict
from django.utils import timezone
from django.contrib.auth.decorators import login_required
from dashboard.sales_scope import day_window
from dashboard.services.alerts import generate_business_alerts
from django.core.paginator import Paginator
from django.db.models import Q, Sum, Avg
from django.contrib.contenttypes.models import ContentType
from accounts.models import *
import json
from accounts.get_business import get_business
from django.views.decorators.http import require_POST

import uuid
from django.http import JsonResponse
from decimal import Decimal, InvalidOperation

from django.db.models import Count
from django.db.models.functions import Coalesce
from datetime import timedelta
from django.db.models import F

import csv
from accounts.csv_utils import safe_row
from django.http import HttpResponse
import io
from django.template.loader import render_to_string
from xhtml2pdf import pisa
from datetime import datetime, timedelta
from inventory.forms import LabelTemplateForm


# =============================================
# HELPER FUNCTIONS
# =============================================


def get_inventory_history_queryset(request, business):

    tab = request.GET.get("tab", "all").strip()

    if tab not in VALID_HISTORY_TABS:
        tab = "all"

    search = request.GET.get("search", "").strip()
    supplier = request.GET.get("supplier", "").strip()
    product = request.GET.get("product", "").strip()
    staff = request.GET.get("staff", "").strip()
    date_from = request.GET.get("date_from", "").strip()
    date_to = request.GET.get("date_to", "").strip()

    queryset = (
        InventoryStockHistory.objects
        .filter(business=business)
        .select_related(
            "inventory",
            "supplier",
            "received_by",
        )
        .order_by("-created_at")
    )

    if tab != "all":
        queryset = queryset.filter(action_type=tab)

    if search:

        queryset = queryset.filter(

            Q(inventory__product_name__icontains=search)

            |

            Q(reference_number__icontains=search)

            |

            Q(invoice_number__icontains=search)

            |

            Q(reference__icontains=search)

            |

            Q(received_by__username__icontains=search)

            |

            Q(received_by__first_name__icontains=search)

            |

            Q(received_by__last_name__icontains=search)

        )

    if supplier:
        queryset = queryset.filter(supplier_id=supplier)

    if product:
        queryset = queryset.filter(inventory_id=product)

    if staff:
        queryset = queryset.filter(received_by_id=staff)

    if date_from:
        queryset = queryset.filter(created_at__date__gte=date_from)

    if date_to:
        queryset = queryset.filter(created_at__date__lte=date_to)

    return queryset

HISTORY_TABS = [
    ("all", "All Activity"),
    ("restock", "Restock"),
    ("sale", "Sale Deduction"),
    ("adjustment", "Manual Adjustment"),
    ("damaged", "Damaged"),
    ("returned", "Returned"),
    ("transfer", "Transfer"),
]

VALID_HISTORY_TABS = {key for key, _ in HISTORY_TABS}

@login_required
def inventory_history(request):

    business = get_business(request)

    # ============================================
    # FILTERS
    # ============================================

    tab = request.GET.get("tab", "all").strip()

    if tab not in VALID_HISTORY_TABS:
        tab = "all"

    search = request.GET.get("search", "").strip()

    supplier = request.GET.get("supplier", "").strip()

    product = request.GET.get("product", "").strip()

    staff = request.GET.get("staff", "").strip()

    date_from = request.GET.get("date_from", "").strip()

    date_to = request.GET.get("date_to", "").strip()

    queryset = get_inventory_history_queryset(
        request,
        business,
    )

    # FIX #18: get_inventory_history_queryset() already applies every filter.
    # The duplicate filtering block that used to live here has been removed.

    # ============================================
    # KPI CALCULATIONS
    # ============================================

    today = timezone.localdate()

    history = InventoryStockHistory.objects.filter(
        business=business
    )

    total_movements = history.count()

    today_movements = history.filter(**day_window(today, today)).count()

    total_stock_in = history.filter(

        action_type__in=[
            "restock",
            "returned",
        ]

    ).aggregate(

        total=Coalesce(
            Sum("quantity"),
            0
        )

    )["total"]

    total_stock_out = history.filter(

        action_type__in=[
            "sale",
            "damaged",
            "transfer",
        ]

    ).aggregate(

        total=Coalesce(
            Sum("quantity"),
            0
        )

    )["total"]

    adjustment_count = history.filter(
        action_type="adjustment"
    ).count()

    damaged_count = history.filter(
        action_type="damaged"
    ).count()

    transfer_count = history.filter(
        action_type="transfer"
    ).count()

    return_count = history.filter(
        action_type="returned"
    ).count()

    # ============================================
    # PAGINATION
    # ============================================

    paginator = Paginator(queryset, 20)

    page_number = request.GET.get("page")

    queryset = paginator.get_page(page_number)

    context = {

        "queryset": queryset,

        "tab": tab,

        "search": search,

        "supplier": supplier,

        "product": product,

        "staff": staff,

        "date_from": date_from,

        "date_to": date_to,

        "tabs": HISTORY_TABS,

        "business": business,

        "title": "Inventory History",

        # KPI

        "total_movements": total_movements,

        "today_movements": today_movements,

        "total_stock_in": total_stock_in,

        "total_stock_out": total_stock_out,

        "adjustment_count": adjustment_count,

        "damaged_count": damaged_count,

        "transfer_count": transfer_count,

        "return_count": return_count,

        # FILTER DROPDOWNS

        "products": Inventory.objects.filter(
            business=business
        ).order_by("product_name"),

        "suppliers": Supplier.objects.filter(
            business=business,
            is_active=True,
        ).order_by("name"),

        "staffs": User.objects.filter(
            staffprofile__business=business
        ).distinct(),

    }

    return render(

        request,

        "inventory/inventory_history.html",

        context,

    )

@login_required
def export_inventory_history_csv(request):

    business = get_business(request)

    queryset = get_inventory_history_queryset(
        request,
        business,
    )

    response = HttpResponse(
        content_type="text/csv"
    )

    response[
        "Content-Disposition"
    ] = 'attachment; filename="inventory_history.csv"'

    writer = csv.writer(response)

    writer.writerow([
        "Product",
        "Movement",
        "Previous Stock",
        "Quantity",
        "Current Stock",
        "Supplier",
        "Invoice",
        "Warehouse",
        "Reference",
        "Performed By",
        "Remarks",
        "Date",
    ])

    for record in queryset:

        writer.writerow(safe_row([

            record.inventory.product_name
            if record.inventory else "",

            record.get_action_type_display(),

            record.previous_stock,
            record.quantity,
            record.new_stock,
            record.supplier_name,
            record.invoice_number,
            record.warehouse,
            record.reference_number,
            record.received_by_name,
            record.remarks,
            record.created_at.strftime(
                "%d %b %Y %H:%M"
            ),

        ]))

    return response

@login_required
def export_inventory_history_pdf(request):

    business = get_business(request)

    queryset = get_inventory_history_queryset(
        request,
        business,
    )

    tab = request.GET.get("tab", "all").strip()
    if tab not in VALID_HISTORY_TABS:
        tab = "all"

    tab_label = dict(HISTORY_TABS).get(tab, "All Activity")

    context = {
        "records": queryset,
        "business": business,
        "tab_label": tab_label,
        "generated_at": timezone.now(),
        "search": request.GET.get("search", "").strip(),
        "supplier": request.GET.get("supplier", "").strip(),
        "product": request.GET.get("product", "").strip(),
        "staff": request.GET.get("staff", "").strip(),
        "date_from": request.GET.get("date_from", "").strip(),
        "date_to": request.GET.get("date_to", "").strip(),
        "total_records": queryset.count(),
    }

    html = translate_html(
        render_to_string("inventory/inventory_history_pdf.html", context),
        pdf_safe(document_language(request, get_business(request))),
    )

    response = HttpResponse(content_type="application/pdf")
    response["Content-Disposition"] = (
        'attachment; filename="inventory_history.pdf"'
    )

    result = io.BytesIO()
    pisa_status = pisa.CreatePDF(
        src=html,
        dest=result,
    )

    if pisa_status.err:
        return HttpResponse(
            "Error generating PDF",
            status=500,
        )

    response.write(result.getvalue())
    return response
