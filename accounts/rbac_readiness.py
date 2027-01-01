"""Is it safe to switch RBAC_MODE from "audit" to "enforce"?  Everything the Permissions check page and the
`rbac_report` command show comes from here, in plain words and for one business only."""
import re
from collections import OrderedDict
from datetime import timedelta

from django.conf import settings
from django.utils import timezone

from accounts.models import AuditLog, StaffProfile
from accounts.rbac import ADMIN, ALL_ROLES, DENIAL_ACTIONS, POLICY

# Plain names for the pages people recognise; anything else is made readable from its URL name.
LABELS = {
    "update_sales": "Edit a sale", "refund_sale": "Refund a sale", "sales_report_pdf": "Sales report (PDF)",
    "tax_list": "Taxes", "tax": "Add a tax", "update_tax": "Edit a tax", "delete_tax": "Delete a tax",
    "discount_list": "Discounts", "discount": "Add a discount", "update_discount": "Edit a discount",
    "delete_discount": "Delete a discount", "delete_customer": "Delete a customer", "update_customer": "Edit a customer",
    "till_closing_list": "Till closings (all)", "till_closing_csv": "Till closings (CSV)",
    "sales_summary": "Sales summary and tax report",
    "debtors": "Debtors", "debtors_csv": "Debtors (CSV)", "customer_statement": "Customer statement", "payment_create": "Take a customer payment",
    "payment_receipt": "Customer payment receipt", "payment_delete": "Delete a customer payment", "customer_credit_limit": "Set a credit limit",
    "debtor_remind": "Email a payment reminder", "debtors_remind_all": "Email reminders to all debtors",
    "debtor_reminder_settings": "Automatic debtor reminders",
    "expense_list": "Expenses", "expense_csv": "Expenses (CSV)", "expense_create": "Add an expense", "expense_update": "Edit an expense",
    "expense_delete": "Delete an expense", "sales_summary_csv": "Sales summary (CSV)",
    "email_summaries": "Email summaries", "email_summary_test": "Send a test summary", "job_retry": "Retry a failed job",
    "activity_log": "Activity log", "activity_log_csv": "Activity log (CSV)",
    "inventory": "Add a product", "update_inventory": "Edit a product", "delete_inventory": "Delete a product",
    "restock_inventory": "Restock", "damaged_inventory": "Record damaged stock", "inventory_history": "Stock history",
    "export_inventory_history_csv": "Stock history (CSV)", "export_inventory_history_pdf": "Stock history (PDF)",
    "supplier_list": "Suppliers", "supplier_detail": "Supplier details", "create_supplier": "Add a supplier",
    "update_supplier": "Edit a supplier", "delete_supplier": "Delete a supplier", "supplier_payment": "Pay a supplier",
    "supplier_payment_history": "Supplier payments", "create_purchase": "Record a purchase", "view_purchase": "View a purchase",
    "post_purchase": "Post a purchase", "purchase_list": "Purchases", "purchase_order_list": "Purchase orders",
    "create_purchase_order": "Create a purchase order", "view_purchase_order": "View a purchase order",
    "goods_receipt_list": "Goods receipts", "create_goods_receipt": "Receive goods", "receive_purchase_order": "Receive an order",
    "view_goods_receipt": "View a goods receipt", "expiry_dashboard": "Expiry dashboard", "add_batch": "Add a batch",
    "dispose_batch": "Dispose of a batch", "export_expiry_csv": "Expiry (CSV)", "product_intelligence": "Product insights",
    "template_list": "Label templates", "template_create": "Create a label template", "template_edit": "Edit a label template",
    "template_delete": "Delete a label template", "product_aliases": "Product nicknames", "delete_product_alias": "Delete a nickname",
    "warehouse_list": "Locations", "warehouse_create": "Add a location", "warehouse_edit": "Edit a location",
    "warehouse_delete": "Delete a location", "product_warehouse_stock": "Stock by location", "transfer_list": "Stock transfers",
    "transfer_create": "Create a transfer", "transfer_detail": "Transfer details", "transfer_dispatch": "Dispatch a transfer",
    "transfer_receive": "Receive a transfer", "transfer_cancel": "Cancel a transfer", "stocktake_list": "Stock takes",
    "stocktake_count": "Count stock", "stocktake_review": "Review a stock take", "stocktake_cancel": "Cancel a stock take",
    "stocktake_csv": "Stock take (CSV)", "category_create": "Add a category", "category_list": "Categories",
    "reorder_categories": "Reorder categories", "edit_category": "Edit a category", "delete_category": "Delete a category",
    "register_staff": "Add staff", "update_staff": "Edit staff", "delete_staff": "Delete staff",
    "deactivate_staff": "Deactivate staff", "reactivate_staff": "Reactivate staff", "business_profile": "Business profile",
    "staff_list": "Staff list", "profit-analytics": "Profit analytics", "ai-insights": "AI insights", "mark_ai_read": "AI insights",
    "permissions_check": "Permissions check", "generate_sku": "Generate a SKU", "generate_barcode": "Generate a barcode",
    "generate_qr": "Generate a QR code", "select": "Pick products", "print": "Print labels",
}
_TRIED = re.compile(r"^(?P<who>.+?) \((?P<role>[^)]*)\) tried (?P<page>\S+) \[(?P<method>[A-Z]+)\]$")


def label(url_name):
    return LABELS.get(url_name) or url_name.replace("_", " ").replace("-", " ").capitalize()


def blocked_pages(role, active=True):
    """Friendly names of the gated pages this role cannot open when enforcing (everything, if deactivated)."""
    names = sorted({label(n) for n, roles in POLICY.items() if not active or role not in roles})
    return names


def build(business, days=30):
    now = timezone.now()
    profiles = list(StaffProfile.objects.filter(business=business).select_related("staff").order_by("staff__username"))
    ids = [p.staff_id for p in profiles if p.staff_id]
    mode = str(getattr(settings, "RBAC_MODE", "audit")).lower()

    roles = OrderedDict()
    for role in (ADMIN, "Branch Manager", "Sales", "Cashier"):
        roles[role] = {"role": role, "people": 0, "blocked": blocked_pages(role)}
    people = []
    for p in profiles:
        role = p.role_type or "No role"
        if role in roles and p.is_active:
            roles[role]["people"] += 1
        people.append({
            "name": (p.staff.get_full_name() or p.staff.get_username()) if p.staff else "(removed user)",
            "username": p.staff.get_username() if p.staff else "",
            "role": role, "active": p.is_active,
            "blocked_count": len(blocked_pages(role, p.is_active)) if role in ALL_ROLES or not p.is_active else len(POLICY),
        })

    since = now - timedelta(days=days)
    names = {p.staff_id: (p.staff.get_username() if p.staff else "") for p in profiles}
    rows = AuditLog.objects.filter(user_id__in=ids, action__in=DENIAL_ACTIONS, created_at__gte=since)
    grouped = OrderedDict()
    for entry in rows.order_by("-created_at")[:2000]:
        m = _TRIED.match(entry.description or "")
        page, method, role = (m.group("page"), m.group("method"), m.group("role")) if m else ((entry.description or "?"), "", "")
        key = (entry.user_id, page, method)
        g = grouped.setdefault(key, {"username": names.get(entry.user_id, ""), "role": role, "page": label(page), "method": method,
                                     "times": 0, "last": entry.created_at})
        g["times"] += 1
    denials = sorted(grouped.values(), key=lambda g: (-g["times"], g["username"]))

    activity = AuditLog.objects.filter(user_id__in=ids, created_at__gte=now - timedelta(days=7)).exclude(action__in=DENIAL_ACTIONS).count()

    warnings = []
    owner_profile = next((p for p in profiles if p.staff_id == business.owner_id), None)
    if owner_profile and (owner_profile.role_type != ADMIN or not owner_profile.is_active):
        warnings.append("The business owner's own account is not an active Admin. After enforcing, the owner would be blocked "
                        "from staff management, the business profile and email summaries. Make the owner an Admin first.")
    if not any(p.role_type == ADMIN and p.is_active for p in profiles):
        warnings.append("There is no active Admin on this business. Nobody could manage staff after enforcing. Add or reactivate an Admin first.")
    no_role = [p.staff.get_username() for p in profiles if p.staff and not p.role_type]
    if no_role:
        warnings.append(f"These people have no role and would be blocked from every gated page: {', '.join(no_role[:8])}.")

    if mode == "enforce":
        verdict, text = "enforcing", "Permissions are being enforced now. Anything above that says \"Access Denied\" was blocked."
    elif mode == "off":
        verdict, text = "off", "Permission checks are switched off. Set RBAC_MODE=audit to start recording, or enforce to turn them on."
    elif warnings:
        verdict, text = "review", "Fix the warnings below first, then enforce."
    elif denials:
        verdict, text = "review", "Some people tried pages their role cannot open. Check each line below: if it was legitimate, give them the right role."
    elif activity < 20:
        verdict, text = "wait", f"Only {activity} actions were recorded in the last 7 days. Keep running in audit mode through a normal working week, then check again."
    else:
        verdict, text = "ready", "Nobody tried a page their role cannot open, and there was normal activity. Enforcing looks safe."
    return {"mode": mode, "days": days, "verdict": verdict, "verdict_text": text, "roles": list(roles.values()), "people": people,
            "denials": denials, "activity_7d": activity, "warnings": warnings}
