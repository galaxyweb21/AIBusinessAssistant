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
from accounts.audit import record as audit_record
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


def get_or_create_default_warehouse(business):
    warehouse = Warehouse.objects.filter(business=business, is_default=True).first()
    if warehouse:
        return warehouse
    return Warehouse.objects.create(business=business, name="Main Warehouse", is_default=True)

def _seed_warehouse_stock(product):
    """
    The first time a product's warehouse breakdown is opened, make sure it
    has at least one WarehouseStock row so the per-warehouse total always
    equals Inventory.stock_quantity. Everything starts out sitting in the
    business's default warehouse.
    """
    if WarehouseStock.objects.filter(product=product).exists():
        return
    default_wh = get_or_create_default_warehouse(product.business)
    WarehouseStock.objects.create(
        business=product.business,
        warehouse=default_wh,
        product=product,
        quantity=product.stock_quantity,
    )

# ==========================================================
# WAREHOUSES
# ==========================================================

@login_required
def warehouse_list(request):
    business = get_business(request)
    warehouses = Warehouse.objects.filter(business=business).annotate(
        total_stock=Sum("stock_levels__quantity")
    ).order_by("name")
    page_obj = Paginator(warehouses, 12).get_page(request.GET.get("page"))
    return render(request, "inventory/warehouses/list.html", {"warehouses": page_obj, "page_obj": page_obj})

@login_required
def warehouse_create(request):
    business = get_business(request)
    if request.method == "POST":
        form = WarehouseForm(request.POST)
        if form.is_valid():
            wh = form.save(commit=False)
            wh.business = business
            wh.save()
            audit_record(request, "Warehouse Created", f"{request.user.username} created warehouse '{wh.name}'.", wh)
            messages.success(request, "Warehouse created.")
            return redirect("warehouse_list")
    else:
        form = WarehouseForm()
    return render(request, "inventory/warehouses/form.html", {"form": form, "is_edit": False})

@login_required
def warehouse_edit(request, pk):
    business = get_business(request)
    warehouse = get_object_or_404(Warehouse, pk=pk, business=business)
    if request.method == "POST":
        form = WarehouseForm(request.POST, instance=warehouse)
        if form.is_valid():
            form.save()
            audit_record(request, "Warehouse Updated", f"{request.user.username} updated warehouse '{warehouse.name}'.", warehouse)
            messages.success(request, "Warehouse updated.")
            return redirect("warehouse_list")
    else:
        form = WarehouseForm(instance=warehouse)
    return render(
        request, "inventory/warehouses/form.html",
        {"form": form, "is_edit": True, "warehouse": warehouse}
    )

@login_required
@require_POST
def warehouse_delete(request, pk):
    business = get_business(request)
    warehouse = get_object_or_404(Warehouse, pk=pk, business=business)

    if warehouse.stock_levels.filter(quantity__gt=0).exists():
        messages.error(request, "Can't delete a warehouse that still holds stock. Transfer it out first.")
        return redirect("warehouse_list")

    wh_name = warehouse.name
    audit_record(request, "Warehouse Deleted", f"{request.user.username} deleted warehouse '{wh_name}'.")
    warehouse.delete()
    messages.success(request, "Warehouse deleted.")
    return redirect("warehouse_list")

# ==========================================================
# PER-PRODUCT WAREHOUSE STOCK
# ==========================================================

@login_required
def product_warehouse_stock(request, product_id):
    business = get_business(request)
    product = get_object_or_404(Inventory, id=product_id, business=business)

    _seed_warehouse_stock(product)

    warehouses = Warehouse.objects.filter(business=business, is_active=True)

    if request.method == "POST":
        new_quantities = {}
        total = 0
        for wh in warehouses:
            raw = request.POST.get(f"qty_{wh.id}", "0")
            try:
                qty = int(raw)
            except ValueError:
                qty = 0
            qty = max(qty, 0)
            new_quantities[wh.id] = qty
            total += qty

        if total != product.stock_quantity:
            messages.error(
                request,
                f"Warehouse quantities must add up to the product's total stock "
                f"({product.stock_quantity}). You entered {total}."
            )
        else:
            moves = []
            with transaction.atomic():
                for wh in warehouses:
                    stock, _ = WarehouseStock.objects.get_or_create(
                        business=business, warehouse=wh, product=product,
                        defaults={"quantity": 0},
                    )
                    if stock.quantity != new_quantities[wh.id]:
                        moves.append(f"{wh.name}: {stock.quantity} -> {new_quantities[wh.id]}")
                    stock.quantity = new_quantities[wh.id]
                    stock.save(update_fields=["quantity", "updated_at"])
                if moves:
                    audit_record(request, "Warehouse Stock Adjusted",
                                 f"{request.user.username} re-split '{product.product_name}' across warehouses ({'; '.join(moves)}).", product)
            messages.success(request, "Warehouse stock updated.")
            return redirect("product_warehouse_stock", product_id=product.id)

    stock_levels = WarehouseStock.objects.filter(
        product=product, warehouse__in=warehouses
    ).select_related("warehouse")
    stock_by_wh = {s.warehouse_id: s.quantity for s in stock_levels}

    rows = [
        {"warehouse": wh, "quantity": stock_by_wh.get(wh.id, 0)}
        for wh in warehouses
    ]

    return render(request, "inventory/warehouses/product_detail.html", {
        "product": product,
        "rows": rows,
    })

# ==========================================================
# STOCK TRANSFERS
# ==========================================================

@login_required
def transfer_list(request):
    business = get_business(request)
    status = request.GET.get("status", "")

    transfers = StockTransfer.objects.filter(business=business).select_related(
        "source_warehouse", "destination_warehouse"
    )
    if status:
        transfers = transfers.filter(status=status)

    transfers = transfers.order_by("-created_at")
    page_obj = Paginator(transfers, 12).get_page(request.GET.get("page"))
    return render(request, "inventory/transfers/list.html", {
        "transfers": page_obj,
        "page_obj": page_obj,
        "status": status,
    })

@login_required
def transfer_create(request):
    business = get_business(request)
    warehouses = Warehouse.objects.filter(business=business, is_active=True)
    products = Inventory.objects.filter(business=business, status="active").order_by("product_name")

    if request.method == "POST":
        source_id = request.POST.get("source_warehouse")
        destination_id = request.POST.get("destination_warehouse")
        notes = request.POST.get("notes", "")
        product_ids = request.POST.getlist("product_id")

        if not source_id or not destination_id:
            messages.error(request, "Choose both a source and a destination warehouse.")
            return redirect("transfer_create")

        if source_id == destination_id:
            messages.error(request, "Source and destination warehouse must be different.")
            return redirect("transfer_create")

        source = get_object_or_404(Warehouse, id=source_id, business=business)
        destination = get_object_or_404(Warehouse, id=destination_id, business=business)

        items = []
        for pid in product_ids:
            raw = request.POST.get(f"qty_{pid}", "0")
            try:
                qty = int(raw)
            except ValueError:
                qty = 0
            if qty > 0:
                items.append((pid, qty))

        if not items:
            messages.error(request, "Add at least one product with a quantity greater than zero.")
            return redirect("transfer_create")

        with transaction.atomic():
            transfer = StockTransfer.objects.create(
                business=business,
                source_warehouse=source,
                destination_warehouse=destination,
                notes=notes,
                requested_by=request.user,
            )
            for pid, qty in items:
                product = get_object_or_404(Inventory, id=pid, business=business)
                StockTransferItem.objects.create(transfer=transfer, product=product, quantity=qty)
            audit_record(request, "Stock Transfer Created",
                         f"{request.user.username} created transfer {transfer.reference_number}: "
                         f"{source.name} -> {destination.name}, {len(items)} product(s), {sum(q for _, q in items)} unit(s) (draft).", transfer)

        messages.success(request, f"Transfer {transfer.reference_number} created as a draft.")
        return redirect("transfer_detail", pk=transfer.id)

    return render(request, "inventory/transfers/create.html", {
        "warehouses": warehouses,
        "products": products,
    })

@login_required
def transfer_detail(request, pk):
    business = get_business(request)
    transfer = get_object_or_404(
        StockTransfer.objects.select_related("source_warehouse", "destination_warehouse"),
        pk=pk, business=business,
    )
    items = transfer.items.select_related("product")
    return render(request, "inventory/transfers/detail.html", {
        "transfer": transfer,
        "items": items,
    })

@login_required
@require_POST
def transfer_dispatch(request, pk):
    business = get_business(request)
    transfer = get_object_or_404(StockTransfer, pk=pk, business=business)
    try:
        transfer.dispatch(user=request.user)
        audit_record(request, "Stock Transfer Dispatched", f"{request.user.username} dispatched transfer {transfer.reference_number}.", transfer)
        messages.success(request, f"Transfer {transfer.reference_number} dispatched.")
    except ValueError as e:
        messages.error(request, str(e))
    return redirect("transfer_detail", pk=pk)

@login_required
@require_POST
def transfer_receive(request, pk):
    business = get_business(request)
    transfer = get_object_or_404(StockTransfer, pk=pk, business=business)
    try:
        transfer.receive(user=request.user)
        audit_record(request, "Stock Transfer Received", f"{request.user.username} received transfer {transfer.reference_number}.", transfer)
        messages.success(request, f"Transfer {transfer.reference_number} received.")
    except ValueError as e:
        messages.error(request, str(e))
    return redirect("transfer_detail", pk=pk)

@login_required
@require_POST
def transfer_cancel(request, pk):
    business = get_business(request)
    transfer = get_object_or_404(StockTransfer, pk=pk, business=business)
    try:
        transfer.cancel(user=request.user)
        audit_record(request, "Stock Transfer Cancelled", f"{request.user.username} cancelled transfer {transfer.reference_number}.", transfer)
        messages.success(request, f"Transfer {transfer.reference_number} cancelled.")
    except ValueError as e:
        messages.error(request, str(e))
    return redirect("transfer_detail", pk=pk)
