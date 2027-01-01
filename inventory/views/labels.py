from django.shortcuts import render, redirect, get_object_or_404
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
from django.http import HttpResponse
import io
from django.template.loader import render_to_string
from xhtml2pdf import pisa
from datetime import datetime, timedelta
from inventory.forms import LabelTemplateForm


# =============================================
# HELPER FUNCTIONS
# =============================================


@login_required
def label_select(request):
    """Step 1: pick which products to print labels for."""
    business = get_business(request)

    query = request.GET.get("q", "").strip()
    preselect_id = request.GET.get("product", "")

    products = Inventory.objects.filter(business=business, status="active")

    if query:
        products = products.filter(
            Q(product_name__icontains=query)
            | Q(sku__icontains=query)
            | Q(barcode__icontains=query)
        )

    products = products.order_by("product_name")

    templates = LabelTemplate.objects.filter(business=business)
    if not templates.exists():
        # Seed one sensible default so the page isn't empty on first use
        LabelTemplate.objects.create(
            business=business,
            name="Standard Shelf Tag (40x30mm)",
            is_default=True,
        )
        templates = LabelTemplate.objects.filter(business=business)

    context = {
        "products": products,
        "templates": templates,
        "query": query,
        "preselect_id": preselect_id,
    }
    return render(request, "inventory/labels/select.html", context)

@login_required
@require_POST
def label_print(request):
    """Step 2: receive the selected products + quantities, render the printable sheet."""
    business = get_business(request)

    product_ids = request.POST.getlist("product_id")
    template_id = request.POST.get("template_id")
    template = get_object_or_404(LabelTemplate, id=template_id, business=business)

    labels = []  # flattened list: one entry per physical label to print
    for pid in product_ids:
        qty_raw = request.POST.get(f"qty_{pid}", "0")
        try:
            qty = int(qty_raw)
        except ValueError:
            qty = 0
        if qty <= 0:
            continue

        product = get_object_or_404(Inventory, id=pid, business=business)
        labels.extend([product] * qty)

        LabelPrintLog.objects.create(
            business=business,
            product=product,
            template=template,
            quantity=qty,
            printed_by=request.user,
        )

    if not labels:
        messages.warning(request, "Select at least one product and a quantity greater than zero.")
        return redirect("select")

    context = {
        "business": business,
        "template": template,
        "labels": labels,
    }
    return render(request, "inventory/labels/print_sheet.html", context)

@login_required
def template_list(request):
    business = get_business(request)
    templates = LabelTemplate.objects.filter(business=business).order_by("-id")
    page_obj = Paginator(templates, 12).get_page(request.GET.get("page"))
    return render(request, "inventory/labels/template_list.html", {"templates": page_obj, "page_obj": page_obj})

@login_required
def template_create(request):
    business = get_business(request)
    if request.method == "POST":
        form = LabelTemplateForm(request.POST)
        if form.is_valid():
            tmpl = form.save(commit=False)
            tmpl.business = business
            tmpl.save()
            messages.success(request, "Label template saved.")
            return redirect("template_list")
    else:
        form = LabelTemplateForm()
    return render(request, "inventory/labels/template_form.html", {"form": form, "is_edit": False})

@login_required
def template_edit(request, pk):
    business = get_business(request)
    template = get_object_or_404(LabelTemplate, pk=pk, business=business)
    if request.method == "POST":
        form = LabelTemplateForm(request.POST, instance=template)
        if form.is_valid():
            form.save()
            messages.success(request, "Label template updated.")
            return redirect("template_list")
    else:
        form = LabelTemplateForm(instance=template)
    return render(
        request, "inventory/labels/template_form.html",
        {"form": form, "is_edit": True, "template": template}
    )

@login_required
@require_POST
def template_delete(request, pk):
    business = get_business(request)
    template = get_object_or_404(LabelTemplate, pk=pk, business=business)
    template.delete()
    messages.success(request, "Label template deleted.")
    return redirect("template_list")
