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
from dashboard.sales_scope import day_range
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
from .products import get_client_ip


@login_required
def supplier_list(request):
    business = get_business(request)

    search = request.GET.get("search", "").strip()

    suppliers = Supplier.objects.filter(business=business)

    if search:
        suppliers = suppliers.filter(
            Q(name__icontains=search) |
            Q(phone__icontains=search) |
            Q(email__icontains=search)
        )

    suppliers = suppliers.order_by("-created_at")

    paginator = Paginator(suppliers, 10)
    page_number = request.GET.get("page")
    suppliers = paginator.get_page(page_number)

    context = {
        "suppliers": suppliers,
        "business": business,
        "search": search,
        "title": "Suppliers",
    }

    return render(request, "suppliers/supplier_list.html", context)

@login_required
@transaction.atomic
def create_supplier(request):
    user = request.user
    business = get_business(request)

    form = SupplierForm(business=business)

    if request.method == "POST":
        form = SupplierForm(request.POST, business=business)

        if form.is_valid():
            supplier = form.save(commit=False)
            supplier.business = business
            supplier.save()
            audit_record(request, "Supplier Created", f"{request.user.username} created supplier '{supplier.name}'.", supplier)

            messages.success(request, f'Supplier "{supplier.name}" created successfully.')
            return redirect("supplier_list")

    context = {
        "user": user,
        "form": form,
        "business": business,
        "title": "Create Supplier",
    }
    return render(request, "suppliers/create_supplier.html", context)

@login_required
@transaction.atomic
def update_supplier(request, pk):
    user = request.user
    business = get_business(request)

    supplier = get_object_or_404(Supplier, id=pk, business=business)

    form = SupplierForm(instance=supplier, business=business)

    if request.method == "POST":
        form = SupplierForm(request.POST, instance=supplier, business=business)

        if form.is_valid():
            changed = ", ".join(form.changed_data)
            form.save()
            audit_record(request, "Supplier Updated", f"{request.user.username} updated supplier '{supplier.name}'" + (f" (changed: {changed})." if changed else "."), supplier)
            messages.success(request, f'Supplier "{supplier.name}" updated successfully.')
            return redirect("supplier_list")

    context = {
        "user": user,
        "form": form,
        "business": business,
        "supplier": supplier,
        "title": "Update Supplier",
    }
    return render(request, "suppliers/create_supplier.html", context)

@login_required
@require_POST
@transaction.atomic
def delete_supplier(request, pk):
    business = get_business(request)

    supplier = get_object_or_404(Supplier, id=pk, business=business)
    supplier_name = supplier.name

    audit_record(request, "Supplier Deleted", f"{request.user.username} deleted supplier '{supplier_name}'.")
    supplier.delete()

    messages.success(request, f'"{supplier_name}" was deleted successfully.')
    return redirect("supplier_list")

# inventory/views.py - Purchase Module

def _generate_purchase_reference():
    """Generate a unique purchase reference."""
    timestamp = timezone.now().strftime("%Y%m%d%H%M%S")
    suffix = uuid.uuid4().hex[:4].upper()
    return f"PUR-{timestamp}-{suffix}"

def _generate_po_reference():
    """Generate a unique purchase order reference."""
    timestamp = timezone.now().strftime("%Y%m%d%H%M%S")
    suffix = uuid.uuid4().hex[:4].upper()
    return f"PO-{timestamp}-{suffix}"

def _generate_grn_reference():
    """Generate a unique goods receipt reference."""
    timestamp = timezone.now().strftime("%Y%m%d%H%M%S")
    suffix = uuid.uuid4().hex[:4].upper()
    return f"GRN-{timestamp}-{suffix}"

# =============================================
# PURCHASE VIEWS
# =============================================

@login_required
@transaction.atomic
def create_purchase(request):
    """Create a new purchase (vendor invoice)."""
    business = get_business(request)

    suppliers = Supplier.objects.filter(business=business, is_active=True).order_by("name")
    products = Inventory.objects.filter(business=business, status="active").order_by("product_name")

    if request.method == "POST":
        supplier_id = request.POST.get("supplier")
        supplier = get_object_or_404(Supplier, id=supplier_id, business=business)

        try:
            items_data = json.loads(request.POST.get("items_json", "[]"))
        except (json.JSONDecodeError, TypeError):
            messages.error(request, "Invalid item data. Please try again.")
            return render(request, "purchases/create_purchase.html", {
                "business": business,
                "suppliers": suppliers,
                "products": products,
            })

        if not items_data:
            messages.error(request, "Add at least one item to the purchase.")
            return render(request, "purchases/create_purchase.html", {
                "business": business,
                "suppliers": suppliers,
                "products": products,
            })

        # Validate and build items
        validated_items = []
        for idx, item in enumerate(items_data, 1):
            try:
                product_id = int(item.get("product_id"))
                qty = int(item.get("qty", 0))
                cost = Decimal(str(item.get("cost", 0)))
                discount = Decimal(str(item.get("discount", 0)))
                tax_percent = Decimal(str(item.get("tax", 0)))
                expiry = item.get("expiry") or None
            except (ValueError, InvalidOperation) as e:
                messages.error(request, f"Item {idx}: Invalid data format.")
                return render(request, "purchases/create_purchase.html", {
                    "business": business, "suppliers": suppliers, "products": products
                })

            if qty <= 0:
                messages.error(request, f"Item {idx}: Quantity must be greater than zero.")
                return render(request, "purchases/create_purchase.html", {
                    "business": business, "suppliers": suppliers, "products": products
                })

            if cost < 0 or discount < 0 or tax_percent < 0:
                messages.error(request, f"Item {idx}: Negative values not allowed.")
                return render(request, "purchases/create_purchase.html", {
                    "business": business, "suppliers": suppliers, "products": products
                })

            product = get_object_or_404(Inventory, id=product_id, business=business)

            # Validate expiry date
            if expiry:
                try:
                    expiry_date = timezone.datetime.strptime(expiry, "%Y-%m-%d").date()
                    if expiry_date <= timezone.localdate():
                        messages.error(request, f"Item {idx}: Expiry date must be in the future.")
                        return render(request, "purchases/create_purchase.html", {
                            "business": business, "suppliers": suppliers, "products": products
                        })
                except ValueError:
                    messages.error(request, f"Item {idx}: Invalid expiry date format.")
                    return render(request, "purchases/create_purchase.html", {
                        "business": business, "suppliers": suppliers, "products": products
                    })
            else:
                expiry_date = None

            validated_items.append({
                "product": product,
                "qty": qty,
                "cost": cost,
                "discount": discount,
                "tax_percent": tax_percent,
                "expiry_date": expiry_date,
            })

        # Get purchase-level discounts
        purchase_discount = Decimal(str(request.POST.get("purchase_discount", "0") or "0"))
        purchase_tax = Decimal(str(request.POST.get("purchase_tax", "0") or "0"))

        # Create purchase
        # FIX #29: "pending" is not in Purchase.STATUS_CHOICES — use "submitted".
        purchase = Purchase.objects.create(
            business=business,
            supplier=supplier,
            reference_number=_generate_purchase_reference(),
            created_by=request.user,
            purchase_discount=purchase_discount,
            purchase_tax_percent=purchase_tax,
            status="submitted",
        )

        # Create purchase items
        for item in validated_items:
            PurchaseItem.objects.create(
                purchase=purchase,
                product=item["product"],
                quantity=item["qty"],
                unit_cost=item["cost"],
                discount=item["discount"],
                tax_percent=item["tax_percent"],
                expiry_date=item["expiry_date"],
            )

        # Calculate totals
        purchase.calculate_totals()

        # FIX #23: supplier.total_purchases is incremented exactly once,
        # on receive (post_purchase). Do NOT increment here — the old code
        # incremented in both create_purchase AND post_purchase, causing
        # every purchase to be counted twice in supplier metrics.
        supplier.last_supply_date = timezone.now()
        supplier.save(update_fields=["last_supply_date"])

        # Create audit log
        AuditLog.objects.create(
            user=request.user,
            action="Purchase Created",
            description=f"{request.user.username} created purchase {purchase.reference_number} from {supplier.name}.",
            content_type=ContentType.objects.get_for_model(Purchase),
            object_id=purchase.id,
            ip_address=get_client_ip(request),
        )

        messages.success(request, f'Purchase "{purchase.reference_number}" created successfully.')
        return redirect("view_purchase", purchase.id)

    context = {
        "business": business,
        "suppliers": suppliers,
        "products": products,
        "title": "Create Purchase",
    }
    return render(request, "purchases/create_purchase.html", context)

@login_required
def purchase_list(request):
    """List all purchases with filtering."""
    business = get_business(request)

    search = request.GET.get("search", "").strip()
    status_filter = request.GET.get("status", "").strip()

    purchases = Purchase.objects.filter(
        business=business
    ).select_related("supplier", "created_by").order_by("-created_at")

    if search:
        purchases = purchases.filter(
            Q(reference_number__icontains=search) |
            Q(supplier__name__icontains=search)
        )

    # FIX #29: use real STATUS_CHOICES values; "pending" is not valid.
    valid_statuses = {"draft", "submitted", "approved", "ordered",
                      "partial", "received", "closed", "cancelled"}
    if status_filter in valid_statuses:
        purchases = purchases.filter(status=status_filter)

    # KPIs
    total_purchases = purchases.count()
    total_value = purchases.aggregate(total=Sum("total_cost"))["total"] or Decimal("0.00")
    total_outstanding = purchases.aggregate(
        total=Sum(F("total_cost") - F("paid_amount"))
    )["total"] or Decimal("0.00")

    # Pagination
    paginator = Paginator(purchases, 15)
    page_obj = paginator.get_page(request.GET.get("page"))

    context = {
        "purchases": page_obj,
        "search": search,
        "status": status_filter,
        "total_purchases": total_purchases,
        "total_value": total_value,
        "total_outstanding": total_outstanding,
        "business": business,
        "title": "Purchases",
    }
    return render(request, "purchases/purchase_list.html", context)

@login_required
def view_purchase(request, pk):
    """View purchase details."""
    business = get_business(request)

    purchase = get_object_or_404(
        Purchase.objects.select_related("supplier", "created_by"),
        id=pk,
        business=business,
    )

    items = purchase.items.select_related("product")
    batches = purchase.batches_created.select_related("product").order_by("expiry_date")
    payments = purchase.payments.all().order_by("-created_at")

    context = {
        "purchase": purchase,
        "items": items,
        "batches": batches,
        "payments": payments,
        "business": business,
        "title": f"Purchase {purchase.reference_number}",
    }
    return render(request, "purchases/view_purchase.html", context)

@login_required
@require_POST
@transaction.atomic
def post_purchase(request, pk):
    """Post/receive a purchase - updates inventory."""
    business = get_business(request)

    purchase = get_object_or_404(
        Purchase.objects.select_for_update(),
        id=pk,
        business=business,
    )

    try:
        purchase.post_purchase(user=request.user)
        messages.success(request, "Purchase received successfully. Inventory updated.")
    except Exception as e:
        messages.error(request, str(e))

    return redirect("view_purchase", pk=purchase.id)

# =============================================
# PURCHASE ORDER VIEWS
# =============================================

@login_required
@transaction.atomic
def create_purchase_order(request):
    """Create a new purchase order."""
    business = get_business(request)

    suppliers = Supplier.objects.filter(business=business, is_active=True).order_by("name")
    products = Inventory.objects.filter(business=business, status="active").order_by("product_name")

    if request.method == "POST":
        supplier_id = request.POST.get("supplier")
        supplier = get_object_or_404(Supplier, id=supplier_id, business=business)

        try:
            items_data = json.loads(request.POST.get("items_json", "[]"))
        except (json.JSONDecodeError, TypeError):
            messages.error(request, "Invalid item data.")
            return render(request, "purchases/create_purchase_order.html", {
                "business": business, "suppliers": suppliers, "products": products
            })

        if not items_data:
            messages.error(request, "Add at least one item.")
            return render(request, "purchases/create_purchase_order.html", {
                "business": business, "suppliers": suppliers, "products": products
            })

        # Create PO
        po = PurchaseOrder.objects.create(
            business=business,
            supplier=supplier,
            reference_number=_generate_po_reference(),
            created_by=request.user,
            expected_date=request.POST.get("expected_date") or None,
            notes=request.POST.get("notes", "").strip(),
            status="issued",
        )

        # Create PO items
        for item in items_data:
            product = get_object_or_404(Inventory, id=item.get("product_id"), business=business)
            expiry = item.get("expiry") or None

            PurchaseOrderItem.objects.create(
                po=po,
                product=product,
                quantity=int(item.get("qty", 0)),
                unit_cost=Decimal(str(item.get("cost", 0))),
                discount=Decimal(str(item.get("discount", 0))),
                tax_percent=Decimal(str(item.get("tax", 0))),
                expiry_date=expiry,
            )

        # Audit log
        AuditLog.objects.create(
            user=request.user,
            action="Purchase Order Created",
            description=f"{request.user.username} created PO {po.reference_number}.",
            content_type=ContentType.objects.get_for_model(PurchaseOrder),
            object_id=po.id,
            ip_address=get_client_ip(request),
        )

        messages.success(request, f'Purchase Order "{po.reference_number}" created successfully.')
        return redirect("view_purchase_order", po.id)

    context = {
        "business": business,
        "suppliers": suppliers,
        "products": products,
        "title": "Create Purchase Order",
    }
    return render(request, "purchases/create_purchase_order.html", context)

@login_required
def purchase_order_list(request):
    """List all purchase orders."""
    business = get_business(request)

    search = request.GET.get("search", "").strip()
    status_filter = request.GET.get("status", "").strip()

    orders = PurchaseOrder.objects.filter(
        business=business
    ).select_related("supplier", "created_by").order_by("-created_at")

    if search:
        orders = orders.filter(
            Q(reference_number__icontains=search) |
            Q(supplier__name__icontains=search)
        )

    if status_filter:
        orders = orders.filter(status=status_filter)

    # KPIs
    total_orders = orders.count()
    pending_orders = orders.filter(status__in=["draft", "issued", "partially_received"]).count()
    received_orders = orders.filter(status="received").count()
    total_value = orders.aggregate(total=Sum("items__total_cost"))["total"] or Decimal("0.00")

    paginator = Paginator(orders, 20)
    page_obj = paginator.get_page(request.GET.get("page"))

    context = {
        "page_obj": page_obj,
        "search": search,
        "status": status_filter,
        "total_orders": total_orders,
        "pending_orders": pending_orders,
        "received_orders": received_orders,
        "total_value": total_value,
        "business": business,
        "title": "Purchase Orders",
    }
    return render(request, "purchases/purchase_order_list.html", context)

@login_required
def view_purchase_order(request, pk):
    """View purchase order details."""
    business = get_business(request)

    po = get_object_or_404(
        PurchaseOrder.objects.select_related("supplier", "created_by"),
        id=pk,
        business=business,
    )

    items = po.items.select_related("product")

    context = {
        "po": po,
        "items": items,
        "business": business,
        "title": f"PO {po.reference_number}",
    }
    return render(request, "purchases/view_purchase_order.html", context)

# =============================================
# GOODS RECEIPT VIEWS
# =============================================

@login_required
@transaction.atomic
def create_goods_receipt(request, po_pk=None):
    """Create a goods receipt from a purchase order or standalone."""
    business = get_business(request)

    po = None
    if po_pk:
        po = get_object_or_404(PurchaseOrder, pk=po_pk, business=business)

    suppliers = Supplier.objects.filter(business=business, is_active=True).order_by("name")
    products = Inventory.objects.filter(business=business, status="active").order_by("product_name")

    if request.method == "POST":
        supplier_id = request.POST.get("supplier")
        if po:
            supplier = po.supplier
        else:
            supplier = get_object_or_404(Supplier, id=supplier_id, business=business)

        try:
            items_data = json.loads(request.POST.get("items_json", "[]"))
        except (json.JSONDecodeError, TypeError):
            messages.error(request, "Invalid item data.")
            return render(request, "purchases/create_goods_receipt.html", {
                "business": business, "suppliers": suppliers, "products": products, "po": po
            })

        if not items_data:
            messages.error(request, "Add at least one item.")
            return render(request, "purchases/create_goods_receipt.html", {
                "business": business, "suppliers": suppliers, "products": products, "po": po
            })

        # Create Purchase (for inventory posting)
        purchase = Purchase.objects.create(
            business=business,
            supplier=supplier,
            reference_number=_generate_purchase_reference(),
            created_by=request.user,
            status="received",
        )

        # Create GRN
        grn = GoodsReceipt.objects.create(
            business=business,
            purchase_order=po,
            purchase=purchase,
            receipt_number=_generate_grn_reference(),
            received_by=request.user,
            received_at=timezone.now(),
            notes=request.POST.get("notes", "").strip(),
            status="received",
        )

        # Create items
        for item in items_data:
            product = get_object_or_404(Inventory, id=item.get("product_id"), business=business)
            qty = int(item.get("qty", 0))
            unit_cost = Decimal(str(item.get("cost", 0)))
            expiry = item.get("expiry") or None

            # Purchase item
            PurchaseItem.objects.create(
                purchase=purchase,
                product=product,
                quantity=qty,
                unit_cost=unit_cost,
                discount=Decimal("0.00"),
                tax_percent=Decimal("0.00"),
                expiry_date=expiry,
            )

            # GRN item
            GoodsReceiptItem.objects.create(
                grn=grn,
                product=product,
                quantity=qty,
                unit_cost=unit_cost,
                expiry_date=expiry,
            )

        # Calculate totals and post
        purchase.calculate_totals()
        purchase.post_purchase(user=request.user)

        # Update PO status
        if po:
            po.status = "received"
            po.save(update_fields=["status"])

        # Audit log
        AuditLog.objects.create(
            user=request.user,
            action="Goods Receipt Created",
            description=f"{request.user.username} received goods via {grn.receipt_number}.",
            content_type=ContentType.objects.get_for_model(GoodsReceipt),
            object_id=grn.id,
            ip_address=get_client_ip(request),
        )

        messages.success(request, f'Goods receipt "{grn.receipt_number}" created successfully.')
        return redirect("view_goods_receipt", grn.id)

    context = {
        "business": business,
        "suppliers": suppliers,
        "products": products,
        "po": po,
        "title": "Create Goods Receipt",
    }
    return render(request, "purchases/create_goods_receipt.html", context)

@login_required
def goods_receipt_list(request):
    """List all goods receipts."""
    business = get_business(request)

    search = request.GET.get("search", "").strip()

    receipts = GoodsReceipt.objects.filter(
        business=business
    ).select_related("purchase_order", "purchase", "received_by").order_by("-created_at")

    if search:
        receipts = receipts.filter(
            Q(receipt_number__icontains=search) |
            Q(purchase__reference_number__icontains=search) |
            Q(purchase_order__reference_number__icontains=search)
        )

    # KPIs
    total_receipts = receipts.count()
    today_receipts = receipts.filter(**day_range("received_at", timezone.localdate(), timezone.localdate())).count()
    pending_receipts = receipts.filter(status="draft").count()
    total_value = receipts.aggregate(
        total=Sum("purchase__total_cost")
    )["total"] or Decimal("0.00")

    paginator = Paginator(receipts, 20)
    page_obj = paginator.get_page(request.GET.get("page"))

    context = {
        "page_obj": page_obj,
        "search": search,
        "total_receipts": total_receipts,
        "today_receipts": today_receipts,
        "pending_receipts": pending_receipts,
        "total_value": total_value,
        "business": business,
        "title": "Goods Receipts",
    }
    return render(request, "purchases/goods_receipt_list.html", context)

@login_required
def view_goods_receipt(request, pk):
    """View goods receipt details."""
    business = get_business(request)

    grn = get_object_or_404(
        GoodsReceipt.objects.select_related("purchase_order", "purchase", "received_by"),
        id=pk,
        business=business,
    )

    items = grn.items.select_related("product")

    context = {
        "grn": grn,
        "items": items,
        "business": business,
        "title": f"GRN {grn.receipt_number}",
    }
    return render(request, "purchases/view_goods_receipt.html", context)

# =============================================
# SUPPLIER PAYMENT VIEWS
# =============================================



@login_required
def supplier_detail(request, pk):
    business = get_business(request)

    supplier = get_object_or_404(Supplier, id=pk, business=business)

    purchases_qs = Purchase.objects.filter(
        supplier=supplier,
        business=business,
    ).select_related("created_by").order_by("-created_at")

    total_purchase_amount = purchases_qs.aggregate(total=Sum("total_cost"))["total"] or 0
    total_paid = purchases_qs.aggregate(total=Sum("paid_amount"))["total"] or 0
    outstanding_amount = total_purchase_amount - total_paid
    total_orders = purchases_qs.count()

    paginator = Paginator(purchases_qs, 10)
    page_number = request.GET.get("page")
    purchases = paginator.get_page(page_number)

    context = {
        "business": business,
        "supplier": supplier,
        "purchases": purchases,
        "total_purchase_amount": total_purchase_amount,
        "total_orders": total_orders,
        "outstanding_amount": outstanding_amount,
        "total_paid": total_paid,
    }

    return render(request, "suppliers/supplier_detail.html", context)

@login_required
@transaction.atomic
def supplier_payment(request, purchase_id):
    """Record a supplier payment."""
    business = get_business(request)

    purchase = get_object_or_404(
        Purchase.objects.select_related("supplier"),
        id=purchase_id,
        business=business,
    )

    if request.method == "POST":
        form = SupplierPaymentForm(request.POST, purchase=purchase)

        if form.is_valid():
            # Create payment
            payment = SupplierPayment.objects.create(
                supplier=purchase.supplier,
                purchase=purchase,
                amount_paid=form.cleaned_data["amount_paid"],
                payment_method=form.cleaned_data["payment_method"],
                external_reference=form.cleaned_data["external_reference"],
                note=form.cleaned_data["note"],
                created_by=request.user,
            )

            # Audit log
            AuditLog.objects.create(
                user=request.user,
                action="Supplier Payment",
                description=f"{request.user.username} paid {payment.amount_paid} to {purchase.supplier.name}.",
                content_type=ContentType.objects.get_for_model(SupplierPayment),
                object_id=payment.id,
                ip_address=get_client_ip(request),
            )

            messages.success(request, f"Payment of GHS {payment.amount_paid} recorded successfully.")
            return redirect("view_purchase", purchase.id)
    else:
        form = SupplierPaymentForm(purchase=purchase)

    context = {
        "purchase": purchase,
        "business": business,
        "form": form,
        "title": "Supplier Payment",
    }
    return render(request, "suppliers/supplier_payment.html", context)

@login_required
def supplier_payment_history(request):
    """View supplier payment history."""
    business = get_business(request)

    search = request.GET.get("search", "").strip()
    status_filter = request.GET.get("status", "").strip()

    payments = SupplierPayment.objects.select_related(
        "supplier", "purchase", "created_by"
    ).filter(
        purchase__business=business
    ).order_by("-created_at")

    if search:
        payments = payments.filter(
            Q(reference__icontains=search) |
            Q(supplier__name__icontains=search) |
            Q(purchase__reference_number__icontains=search)
        )

    if status_filter in ["pending", "partial", "paid"]:
        payments = payments.filter(purchase__payment_status=status_filter)

    paginator = Paginator(payments, 15)
    page_obj = paginator.get_page(request.GET.get("page"))

    context = {
        "business": business,
        "page_obj": page_obj,
        "search": search,
        "status": status_filter,
        "title": "Payment History",
    }
    return render(request, "suppliers/supplier_payment_history.html", context)

# =============================================
# API VIEWS
# =============================================

def pending_po_count_api(request):
    """API endpoint for pending PO count."""
    business = get_business(request)
    count = PurchaseOrder.objects.filter(
        business=business,
        status__in=["draft", "issued", "partially_received"]
    ).count()
    return JsonResponse({"count": count})

def low_stock_count_api(request):
    """API endpoint for low stock count."""
    business = get_business(request)
    count = Inventory.objects.filter(
        business=business,
        stock_quantity__lte=5,
        stock_quantity__gt=0
    ).count()
    return JsonResponse({"count": count})
