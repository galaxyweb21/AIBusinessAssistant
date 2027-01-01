"""Role-based access control as data: one policy table, one middleware.

Roles (StaffProfile.role_type): Admin, Branch Manager, Sales, Cashier.
Policy maps URL *names* to the roles allowed to reach them. URL names that are
not listed here are not gated (e.g. dashboard, accounts, business), and a test
guarantees every inventory/sales/catalog URL name is classified, so new routes
cannot silently skip the policy.

RBAC_MODE (settings / env):
  "audit"   (default) log what WOULD be denied, allow everything - safe rollout
  "enforce" deny with 403 (JSON) or a message + redirect (pages)
  "off"     disabled
Deactivated staff (StaffProfile.is_active=False) are denied everywhere gated.
"""
import logging

from django.conf import settings
from django.contrib import messages
from django.http import JsonResponse
from django.shortcuts import redirect

logger = logging.getLogger("rbac")

ADMIN = "Admin"
MANAGER = "Branch Manager"
SALES = "Sales"
CASHIER = "Cashier"

ALL_ROLES = frozenset({ADMIN, MANAGER, SALES, CASHIER})
SELLING = ALL_ROLES                       # run the till, look up customers/receipts
CUSTOMER_EDIT = frozenset({ADMIN, MANAGER, SALES})
MANAGEMENT = frozenset({ADMIN, MANAGER})  # stock, purchasing, pricing, refunds, reports

POLICY = {}


def _grant(roles, *names):
    for name in names:
        POLICY[name] = roles


# ---- Sales: everyone who sells ------------------------------------------
_grant(SELLING, "sales", "sales_quote", "barcode_lookup", "check_or_create_customer", "pos_receipt",
       "proforma_invoice", "sale-detail-api", "sale_pdf", "view_sales", "customers",
       "customers_purchase")
_grant(CUSTOMER_EDIT, "update_customer", "customer_credit_limit")
_grant(SELLING, "debtors", "customer_statement", "payment_create", "payment_receipt")
_grant(MANAGEMENT, "debtors_csv", "payment_delete", "debtors_remind_all", "debtor_reminder_settings")
_grant(SELLING, "debtor_remind")
# ---- Sales: management only ---------------------------------------------
_grant(MANAGEMENT, "delete_customer", "update_sales", "refund_sale", "sales_report_pdf",
       "tax_list", "tax", "update_tax", "delete_tax",
       "discount_list", "discount", "update_discount", "delete_discount")

_grant(SELLING, "till_close", "till_closing_detail")
_grant(MANAGEMENT, "expense_list", "expense_csv", "expense_create", "expense_update", "expense_delete")
_grant(MANAGEMENT, "sales_summary", "sales_summary_csv", "till_closing_list", "till_closing_csv")

_grant(frozenset({ADMIN}), "email_summaries", "email_summary_test", "job_retry", "permissions_check")
_grant(MANAGEMENT, "activity_log", "activity_log_csv")

# ---- Inventory: read-only stock view + sidebar counters for everyone -----
_grant(ALL_ROLES, "view_inventory", "low_stock_count_api", "pending_po_count_api")
# ---- Inventory: everything else is management ----------------------------
_grant(MANAGEMENT,
       "inventory", "update_inventory", "delete_inventory", "restock_inventory",
       "damaged_inventory", "inventory_history", "export_inventory_history_csv",
       "export_inventory_history_pdf", "generate_sku", "generate_barcode", "generate_qr",
       "supplier_list", "supplier_detail", "create_supplier", "update_supplier",
       "delete_supplier", "supplier_payment", "supplier_payment_history",
       "create_purchase", "view_purchase", "post_purchase", "purchase_list",
       "purchase_order_list", "create_purchase_order", "view_purchase_order",
       "goods_receipt_list", "create_goods_receipt", "receive_purchase_order",
       "view_goods_receipt", "expiry_dashboard", "add_batch", "dispose_batch",
       "export_expiry_csv", "product_intelligence", "select", "print",
       "template_list", "template_create", "template_edit", "template_delete",
       "product_aliases", "delete_product_alias",
       "warehouse_list", "warehouse_create", "warehouse_edit", "warehouse_delete",
       "product_warehouse_stock", "transfer_list", "transfer_create", "transfer_detail",
       "transfer_dispatch", "transfer_receive", "transfer_cancel",
       "stocktake_list", "stocktake_count", "stocktake_review", "stocktake_cancel", "stocktake_csv")

# ---- Catalog --------------------------------------------------------------
_grant(MANAGEMENT, "category_create", "category_list", "reorder_categories",
       "edit_category", "delete_category")


# ---- Accounts: staff administration & business settings ------------------
# (register_staff had no role check at all: any signed-in user could create an Admin.)
ADMIN_ONLY = frozenset({ADMIN})
_grant(ADMIN_ONLY, "register_staff", "update_staff", "delete_staff", "deactivate_staff",
       "reactivate_staff", "business_profile")
_grant(MANAGEMENT, "staff_list")

# ---- Dashboard: profit and AI features (costs/margins are management data) -
_grant(MANAGEMENT, "profit-analytics", "ai-insights", "mark_ai_read")
# The chat is open to everyone who signs in; what it will answer depends on the role (see direct_answers.py)
_grant(ALL_ROLES, "ai-chat", "ai-chat-history")


def allowed_roles(url_name):
    """Roles allowed for a URL name, or None when the route is not gated."""
    return POLICY.get(url_name)


class Access:
    """Resolve a user's staff roles once, then answer any number of url-name checks."""

    def __init__(self, user):
        self.superuser = bool(getattr(user, "is_superuser", False))
        self.has_profile = False
        self.active_roles = set()
        if not self.superuser and getattr(user, "is_authenticated", False):
            from accounts.models import StaffProfile  # local import: avoid app-loading cycles

            rows = list(StaffProfile.objects.filter(staff=user).values_list("role_type", "is_active"))
            self.has_profile = bool(rows)
            self.active_roles = {role for role, active in rows if active}

    def may(self, url_name):
        roles = allowed_roles(url_name)
        if roles is None or self.superuser or not self.has_profile:
            # not gated / superuser / no staff profile (the views themselves 404; nothing to enforce)
            return True
        return bool(self.active_roles & roles)


def user_may_access(user, url_name):
    return Access(user).may(url_name)


def enforcing():
    return str(getattr(settings, "RBAC_MODE", "audit")).lower() == "enforce"


def can_see(user, url_name):
    """UI helper: hide things only when RBAC is actually enforced."""
    return (not enforcing()) or user_may_access(user, url_name)


class Can(dict):
    """Template helper: ``{% if can.supplier_list %}``. Unknown names are allowed."""

    def __missing__(self, key):
        return True


def rbac_can(request):
    """Context processor. Everything is visible unless RBAC_MODE=enforce."""
    user = getattr(request, "user", None)
    if user is None or not user.is_authenticated or not enforcing():
        return {"can": Can()}
    access = Access(user)
    allowed = {name: access.may(name) for name in POLICY}
    # url names like "profit-analytics" are not valid template identifiers: add "profit_analytics"
    allowed.update({name.replace("-", "_"): ok for name, ok in list(allowed.items()) if "-" in name})
    return {"can": Can(allowed)}


def _wants_json(request, url_name):
    return (
        request.headers.get("x-requested-with") == "XMLHttpRequest"
        or "application/json" in request.headers.get("accept", "")
        or url_name.endswith(("_api", "-api"))
        or request.path.startswith("/api/")
    )


DENIAL_ACTIONS = ("Access Denied", "Access Would Be Denied")


def _record_denial(request, user, url_name, enforced):
    """Put the denial in the activity log (visible to managers), at most once per user+page per 10 minutes."""
    from datetime import timedelta

    from django.db import DatabaseError
    from django.utils import timezone

    from accounts.models import AuditLog, StaffProfile
    action = DENIAL_ACTIONS[0] if enforced else DENIAL_ACTIONS[1]
    try:
        role = ", ".join(sorted(StaffProfile.objects.filter(staff=user).values_list("role_type", flat=True))) or "no role"
        description = f"{user.get_username()} ({role}) tried {url_name} [{request.method}]"
        recent = AuditLog.objects.filter(user=user, action=action, description=description,
                                         created_at__gte=timezone.now() - timedelta(minutes=10))
        if not recent.exists():
            from accounts.utils import get_client_ip
            AuditLog.objects.create(user=user, action=action, description=description, ip_address=get_client_ip(request))
    except DatabaseError:
        logger.exception("Could not record the access denial")


class RBACMiddleware:
    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        return self.get_response(request)

    def process_view(self, request, view_func, view_args, view_kwargs):
        mode = str(getattr(settings, "RBAC_MODE", "audit")).lower()
        match = request.resolver_match
        if mode == "off" or match is None or not match.url_name:
            return None
        user = getattr(request, "user", None)
        if user is None or not user.is_authenticated:
            return None  # login_required handles anonymous users
        if user_may_access(user, match.url_name):
            return None

        logger.warning(
            "RBAC %s: user=%s url=%s method=%s",
            "DENY" if mode == "enforce" else "WOULD-DENY (audit mode)",
            user.pk, match.url_name, request.method,
        )
        _record_denial(request, user, match.url_name, enforced=(mode == "enforce"))
        if mode != "enforce":
            return None
        if _wants_json(request, match.url_name):
            return JsonResponse({"error": "You do not have permission to do this."}, status=403)
        messages.error(request, "You do not have permission to access that page.")
        return redirect("index")
