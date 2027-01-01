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


def get_client_ip(request):
    """Get client IP address from request."""
    x_forwarded_for = request.META.get('HTTP_X_FORWARDED_FOR')
    if x_forwarded_for:
        return x_forwarded_for.split(',')[0]
    return request.META.get('REMOTE_ADDR')

@login_required
def generate_sku(request):

    sku = f"SKU-{uuid.uuid4().hex[:8].upper()}"

    return JsonResponse({
        "value": sku
    })

@login_required
def generate_barcode(request):

    barcode = str(uuid.uuid4().int)[:12]

    return JsonResponse({
        "value": barcode
    })

@login_required
def generate_qr(request):

    qr = f"QR-{uuid.uuid4().hex[:8].upper()}"

    return JsonResponse({
        "value": qr
    })

# ==========================================================
# views.py
# ==========================================================


TRACKED_FIELDS = [
    "product_name", "category", "brand", "unit", "description",
    "sku", "barcode", "qr_code",
    "cost_price", "selling_price",
    "stock_quantity", "minimum_stock", "maximum_stock",
    "reorder_level", "reorder_quantity",
    "featured", "track_stock", "status",
]

def _snapshot_inventory(instance):
    """Capture a flat, comparable string snapshot of tracked fields."""
    snapshot = {}
    for field_name in TRACKED_FIELDS:
        value = getattr(instance, field_name)
        snapshot[field_name] = str(value) if value is not None else ""
    return snapshot

def _diff_inventory(old_snapshot, instance):
    """Compare a prior snapshot against the current instance state."""
    changes = []
    for field_name in TRACKED_FIELDS:
        old_value = old_snapshot.get(field_name, "")
        new_value = getattr(instance, field_name)
        new_value = str(new_value) if new_value is not None else ""
        if old_value != new_value:
            changes.append(f"{field_name}: '{old_value}' → '{new_value}'")
    return changes

@login_required
@transaction.atomic
def inventory(request):
    """Create a new inventory item (unchanged from your existing view)."""
    user = request.user
    business = get_business(request)

    form = InventoryForm(business=business)

    if request.method == 'POST':
        form = InventoryForm(request.POST, request.FILES, business=business)

        if form.is_valid():
            new_inventory = form.save(commit=False)
            new_inventory.business = business

            if Inventory.objects.filter(
                    product_name=new_inventory.product_name,
                    business=business
            ).exists():
                messages.error(
                    request,
                    f'Sorry product "{new_inventory.product_name}" already exists.'
                )
                return redirect('inventory')

            new_inventory.save()

            AuditLog.objects.create(
                user=request.user,
                action="Inventory Created",
                description=(
                    f"{request.user.username} added new product "
                    f"'{new_inventory.product_name}' "
                    f"(Qty: {new_inventory.stock_quantity}) "
                    f"to inventory."
                ),
                content_type=ContentType.objects.get_for_model(Inventory),
                object_id=new_inventory.id,
                ip_address=request.META.get("REMOTE_ADDR"),
            )

            messages.success(request, 'Inventory created successfully.')
            return redirect('view_inventory')

    context = {
        "form": form,
        "user": user,
        "business": business,
        "title": "Add Inventory",
    }
    return render(request, 'inventory/inventory.html', context)

@login_required
@transaction.atomic
def update_inventory(request, pk):
    """Update an existing inventory item, scoped to the current business."""
    user = request.user
    business = get_business(request)

    inventory_obj = get_object_or_404(
        Inventory.objects.select_related("category", "business"),
        pk=pk,
        business=business,
    )

    if request.method == 'POST':
        # Snapshot MUST be taken before the form binds — ModelForm.is_valid()
        # mutates self.instance in place during full_clean(), so capturing
        # "before" state after is_valid() would already show "after" values.
        old_snapshot = _snapshot_inventory(inventory_obj)
        had_image_before = bool(inventory_obj.product_image)

        form = InventoryForm(
            request.POST,
            request.FILES,
            instance=inventory_obj,
            business=business,
        )

        if form.is_valid():
            product_name = form.cleaned_data["product_name"]

            duplicate_exists = (
                Inventory.objects.filter(
                    product_name=product_name,
                    business=business,
                )
                .exclude(pk=inventory_obj.pk)
                .exists()
            )

            if duplicate_exists:
                form.add_error(
                    "product_name",
                    f'Product "{product_name}" already exists in your inventory.'
                )
            else:
                updated_inventory = form.save(commit=False)
                updated_inventory.business = business
                updated_inventory.save()

                changes = _diff_inventory(old_snapshot, updated_inventory)

                if "product_image" in form.changed_data:
                    now_has_image = bool(updated_inventory.product_image)
                    if now_has_image and not had_image_before:
                        changes.append("image added")
                    elif now_has_image and had_image_before:
                        changes.append("image replaced")
                    elif not now_has_image and had_image_before:
                        changes.append("image removed")

                change_summary = "; ".join(changes) if changes else "no field changes"

                AuditLog.objects.create(
                    user=request.user,
                    action="Inventory Updated",
                    description=(
                        f"{request.user.username} updated product "
                        f"'{updated_inventory.product_name}' "
                        f"(ID: {updated_inventory.id}). Changes: {change_summary}."
                    ),
                    content_type=ContentType.objects.get_for_model(Inventory),
                    object_id=updated_inventory.id,
                    ip_address=request.META.get("REMOTE_ADDR"),
                )

                messages.success(request, 'Inventory updated successfully.')
                return redirect('view_inventory')
    else:
        form = InventoryForm(instance=inventory_obj, business=business)

    context = {
        "form": form,
        "user": user,
        "business": business,
        "title": "Update Inventory",
        "inventory": inventory_obj,
    }
    return render(request, 'inventory/inventory.html', context)

@login_required
@require_POST
@transaction.atomic
def delete_inventory(request, pk):
    """Delete an inventory item, scoped to the current business."""
    business = get_business(request)

    inventory_obj = get_object_or_404(
        Inventory,
        pk=pk,
        business=business,
    )

    product_name = inventory_obj.product_name
    inventory_id = inventory_obj.id

    inventory_obj.delete()

    AuditLog.objects.create(
        user=request.user,
        action="Inventory Deleted",
        description=(
            f"{request.user.username} deleted product "
            f"'{product_name}' (ID: {inventory_id}) from inventory."
        ),
        content_type=ContentType.objects.get_for_model(Inventory),
        object_id=inventory_id,
        ip_address=request.META.get("REMOTE_ADDR"),
    )

    messages.success(request, f'"{product_name}" was deleted successfully.')
    return redirect('view_inventory')

@login_required
@transaction.atomic
def view_inventory(request):
    user = request.user

    business = get_business(request)

    search = request.GET.get(
        'search',
        ''
    ).strip()

    queryset = Inventory.objects.filter(
        business=business
    )

    # SEARCH
    if search:
        queryset = queryset.filter(

            Q(product_name__icontains=search)

        )

    queryset = queryset.order_by('-id')

    # PAGINATION
    paginator = Paginator(
        queryset,
        10  # 10 products per page
    )

    page_number = request.GET.get(
        'page'
    )

    inventory_items = paginator.get_page(
        page_number
    )

    context = {

        "user": user,
        "business": business,

        "queryset": inventory_items,

        "search": search,

        "title": f"Inventory - {business.name}",

    }

    return render(
        request,
        'inventory/view_inventory.html',
        context
    )

@login_required
@transaction.atomic
def restock_inventory(request, pk):
    business = get_business(request)
    product = get_object_or_404(
        Inventory.objects.select_related("category"),
        pk=pk,
        business=business,
    )

    history = (
        InventoryStockHistory.objects
        .filter(inventory=product)
        .select_related("supplier", "received_by")
        .order_by("-created_at")
    )

    now = timezone.now()

    monthly_restocked = (
        history.filter(
            action_type="restock",
            created_at__month=now.month,
            created_at__year=now.year,
        ).aggregate(total=Sum("quantity"))["total"]
        or 0
    )

    total_restocked = (
        history.filter(action_type="restock")
        .aggregate(total=Sum("quantity"))["total"]
        or 0
    )

    recent_suppliers = list(
        history.exclude(supplier=None)
        .values_list("supplier__name", flat=True)
        .distinct()[:5]
    )

    average_purchase_cost = (
        history.filter(action_type="restock")
        .exclude(purchase_cost=0)
        .aggregate(avg=Avg("purchase_cost"))["avg"]
        or product.cost_price
    )

    last_restock = history.filter(action_type="restock").first()

    if request.method == "POST":
        form = RestockForm(request.POST, business=business)

        if form.is_valid():
            add_qty = form.cleaned_data["quantity"]
            note = form.cleaned_data["note"]
            supplier = form.cleaned_data.get("supplier")
            invoice_number = form.cleaned_data.get("invoice_number") or ""
            purchase_cost = form.cleaned_data.get("purchase_cost") or product.cost_price

            # Lock the row for the duration of this transaction so two
            # concurrent restocks can't both read the same "before" stock
            # and silently overwrite each other.
            locked_item = Inventory.objects.select_for_update().get(pk=product.pk)

            previous_stock = locked_item.stock_quantity
            new_stock = previous_stock + add_qty

            locked_item.stock_quantity = new_stock
            locked_item.save(update_fields=["stock_quantity", "updated_at"])

            reference_number = (
                f"RST-{locked_item.id}-{timezone.now().strftime('%Y%m%d%H%M%S')}"
            )

            AuditLog.objects.create(
                user=request.user,
                action="Inventory Restock",
                description=(
                    f"{request.user.username} restocked "
                    f"'{locked_item.product_name}' by {add_qty} units. "
                    f"New stock: {new_stock}"
                ),
                content_type=ContentType.objects.get_for_model(Inventory),
                object_id=locked_item.id,
                ip_address=request.META.get("REMOTE_ADDR"),
            )

            InventoryStockHistory.objects.create(
                business=business,
                inventory=locked_item,
                previous_stock=previous_stock,
                quantity=add_qty,
                new_stock=new_stock,
                action_type="restock",
                received_by=request.user,
                supplier=supplier,
                invoice_number=invoice_number,
                purchase_cost=purchase_cost,
                received_date=timezone.localdate(),
                note=note or f"Restocked {add_qty} units",
                reference_number=reference_number,
            )

            # FIX #10: keep InventoryMovement in sync with InventoryStockHistory
            # so services.py / StockTransfer / Purchase all show the same truth.
            InventoryMovement.objects.create(
                business=business,
                product=locked_item,
                movement_type="restock",
                quantity=add_qty,
                before_quantity=previous_stock,
                after_quantity=new_stock,
                unit_cost=purchase_cost or locked_item.cost_price,
                total_cost=Decimal(add_qty) * (purchase_cost or locked_item.cost_price),
                reference=reference_number,
                notes=note or f"Restocked {add_qty} units",
                created_by=request.user,
            )

            generate_business_alerts(business)

            messages.success(
                request,
                f'"{locked_item.product_name}" restocked successfully. '
                f'New stock: {new_stock}.'
            )
            return redirect("view_inventory")
    else:
        form = RestockForm(business=business)

    current_stock = product.stock_quantity
    minimum_stock = product.minimum_stock
    maximum_stock = product.maximum_stock
    reorder_level = product.reorder_level

    inventory_value = Decimal(product.stock_quantity) * product.cost_price

    if maximum_stock and maximum_stock > current_stock:
        suggested_quantity = maximum_stock - current_stock
    else:
        suggested_quantity = product.reorder_quantity or 0

    if current_stock <= minimum_stock:
        stock_status = "Critical"
    elif current_stock <= reorder_level:
        stock_status = "Low"
    elif maximum_stock and current_stock >= maximum_stock:
        stock_status = "Overstock"
    else:
        stock_status = "Healthy"

    # Health meter position (0-100), relative to the max-stock band.
    if maximum_stock and maximum_stock > 0:
        health_percent = max(0, min(100, round((current_stock / maximum_stock) * 100)))
    else:
        health_percent = 100 if current_stock > minimum_stock else 0

    context = {
        "form": form,
        "product": product,
        "item_history": history[:10],
        "current_stock": current_stock,
        "minimum_stock": minimum_stock,
        "maximum_stock": maximum_stock,
        "reorder_level": reorder_level,
        "inventory_value": inventory_value,
        "average_purchase_cost": average_purchase_cost,
        "total_restocked": total_restocked,
        "monthly_restocked": monthly_restocked,
        "suggested_quantity": suggested_quantity,
        "stock_status": stock_status,
        "health_percent": health_percent,
        "recent_suppliers": recent_suppliers,
        "last_restock": last_restock,
        "title": f"Restock — {product.product_name}",
    }
    return render(request, "inventory/restock_inventory.html", context)

@login_required
@transaction.atomic
def damaged_inventory(request, pk):
    business = get_business(request)
    item = get_object_or_404(
        Inventory.objects.select_related("category"),
        pk=pk,
        business=business,
    )

    if request.method == "POST":
        form = DamageForm(request.POST, item=item)

        if form.is_valid():
            damaged_qty = form.cleaned_data["quantity"]
            note = form.cleaned_data["note"]

            # Lock the row, then re-validate against the locked value —
            # the form's clean_quantity() already checked stock, but that
            # check ran before the lock, so a concurrent request could have
            # changed stock in between. Re-check post-lock before writing.
            locked_item = Inventory.objects.select_for_update().get(pk=item.pk)

            if damaged_qty > locked_item.stock_quantity:
                form.add_error(
                    "quantity",
                    f"Only {locked_item.stock_quantity} unit(s) currently in "
                    f"stock — cannot mark {damaged_qty} as damaged."
                )
            else:
                previous_stock = locked_item.stock_quantity
                new_stock = previous_stock - damaged_qty

                locked_item.stock_quantity = new_stock
                locked_item.save(update_fields=["stock_quantity", "updated_at"])

                reference_number = (
                    f"DMG-{locked_item.id}-{timezone.now().strftime('%Y%m%d%H%M%S')}"
                )

                AuditLog.objects.create(
                    user=request.user,
                    action="Inventory Damage",
                    description=(
                        f"{request.user.username} marked "
                        f"{damaged_qty} units of '{locked_item.product_name}' as damaged. "
                        f"Remaining stock: {new_stock}"
                    ),
                    content_type=ContentType.objects.get_for_model(Inventory),
                    object_id=locked_item.id,
                    ip_address=request.META.get("REMOTE_ADDR"),
                )

                InventoryStockHistory.objects.create(
                    business=business,
                    inventory=locked_item,
                    previous_stock=previous_stock,
                    quantity=-damaged_qty,
                    new_stock=new_stock,
                    action_type="damaged",
                    received_by=request.user,
                    note=note or f"Damaged {damaged_qty} units",
                    reference_number=reference_number,
                )

                # FIX #10: sync InventoryMovement with InventoryStockHistory
                InventoryMovement.objects.create(
                    business=business,
                    product=locked_item,
                    movement_type="damage",
                    quantity=damaged_qty,
                    before_quantity=previous_stock,
                    after_quantity=new_stock,
                    unit_cost=locked_item.cost_price,
                    total_cost=Decimal(damaged_qty) * locked_item.cost_price,
                    reference=reference_number,
                    notes=note or f"Damaged {damaged_qty} units",
                    created_by=request.user,
                )

                generate_business_alerts(business)

                messages.success(
                    request,
                    f'{damaged_qty} unit(s) of "{locked_item.product_name}" marked as damaged. '
                    f'Remaining stock: {new_stock}.'
                )
                return redirect("view_inventory")
    else:
        form = DamageForm(item=item)

    item_history = item.history.all()[:10]

    context = {
        "item": item,
        "item_history": item_history,
        "form": form,
        "title": f"Mark Damaged — {item.product_name}",
    }
    return render(request, "inventory/damaged_inventory.html", context)
