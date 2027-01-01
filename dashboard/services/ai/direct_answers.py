"""Answers the assistant can give straight from the business's own records (no AI provider needed).

Every topic is marked `sensitive` when it exposes money, staff or supplier information: those are only given to
managers and administrators. Everything is scoped to the one business passed in.
"""
from dashboard.sales_scope import COUNTED
import re
from datetime import datetime, time, timedelta
from decimal import Decimal

from django.db.models import DecimalField, ExpressionWrapper, F, Sum
from django.utils import timezone

REFUSAL = ("Sales, profit, supplier, staff and activity figures are only available to managers and administrators. "
           "I can still help with stock, products, customers, expiry dates, taxes and discounts, and with how to "
           "do things in the app.")


def money(value):
    return f"GH¢{(value or Decimal('0')):,.2f}"


# ---------------------------------------------------------------- periods
def parse_period(q, default="today"):
    """-> (start_date, end_date, label). Dates are inclusive."""
    today = timezone.localdate()
    week_start = today - timedelta(days=today.weekday())
    if "yesterday" in q:
        return today - timedelta(days=1), today - timedelta(days=1), "Yesterday"
    if "last week" in q:
        return week_start - timedelta(days=7), week_start - timedelta(days=1), "Last week"
    if "last month" in q:
        end = today.replace(day=1) - timedelta(days=1)
        return end.replace(day=1), end, "Last month"
    if "this week" in q or "weekly" in q:
        return week_start, today, "This week"
    if "this month" in q or "monthly" in q:
        return today.replace(day=1), today, "This month"
    if "this year" in q or "year to date" in q:
        return today.replace(month=1, day=1), today, "This year"
    if "all time" in q or "overall" in q or "ever" in q.split():
        return None, None, "All time"
    if default == "today" or "today" in q:
        return today, today, "Today"
    return None, None, "All time"


def bounds(start, end):
    if start is None:
        return None, None
    tz = timezone.get_current_timezone()
    return (timezone.make_aware(datetime.combine(start, time.min), tz),
            timezone.make_aware(datetime.combine(end + timedelta(days=1), time.min), tz))


def sales_between(business, start, end):
    from sales.models import Sale
    qs = Sale.objects.filter(business=business, status__in=COUNTED)
    lo, hi = bounds(start, end)
    return qs.filter(created_at__gte=lo, created_at__lt=hi) if lo else qs


# ---------------------------------------------------------------- how-to guidance
HOWTO = [
    (r"refund|return", "To refund a sale: Sales history, open the sale, then Refund (managers and administrators only). "
                       "Stock is put back and the refund is recorded in the activity log."),
    (r"receipt|pro ?forma|invoice", "Open Sales history, choose the sale, then Receipt or Pro forma invoice. Both open on a new tab "
                                     "so the till stays ready for the next customer."),
    (r"purchase order", "Purchase orders, then New purchase order: pick the supplier, add the products and quantities, save, "
                        "then issue it. When goods arrive, record them under Goods receipts."),
    (r"goods receipt|receive goods|receiving|goods received", "Goods receipts, then New goods receipt: choose the purchase order, enter what "
                                                              "arrived and save. Stock goes up automatically."),
    (r"purchase|buy stock|supplier invoice", "Purchases, then New purchase: choose the supplier, add the items and costs, save, and record "
                                             "any payment. Use Supplier payments to see what you still owe."),
    (r"supplier", "Suppliers, then Add supplier: enter the name and contact details. You can then pick them on purchases and restocks."),
    (r"expiry|expire|batch", "Expiry tracking, then Add batch: choose the product, batch number, quantity and expiry date. Tick "
                             "\"also add to stock\" if you have not restocked it yet. Dispose of expired batches from the same page."),
    (r"restock|add stock|receive stock|stock in", "Inventory, find the product, then Restock: enter the quantity and supplier. The movement "
                                                  "appears in Inventory history."),
    (r"damage|spoil|write ?off", "Inventory, find the product, then Damaged: enter the quantity and the reason. It is removed from stock "
                                 "and recorded in Inventory history."),
    (r"transfer|move stock", "Stock transfers, then New transfer: choose the source and destination warehouses, add products and "
                             "quantities, dispatch it, and mark it received at the other end."),
    (r"warehouse", "Warehouses, then Add warehouse: enter a name and location. Mark one as the default."),
    (r"label|barcode|qr", "Print labels: choose the products, pick a label template (Label templates lets you create sizes), then print."),
    (r"categor", "Categories, then Add category. Pick the category when you add or edit a product so it shows in the till filters."),
    (r"add (a |new )?product|new product|create (a )?product|add item", "Inventory, then Add product: enter the name, cost and selling price and "
                                                                       "opening stock. Leave SKU blank to generate one automatically."),
    (r"customer", "Customers, then Add customer, or type the name at the till. Open a customer to see their purchase history."),
    (r"staff|employee|cashier|user account|new user", "Staff, then Add staff (administrators only): enter their details and choose a role "
                                                     "(Administrator, Branch Manager, Sales or Cashier). Deactivate people who leave."),
    (r"tax", "Taxes, then Add tax: enter the name and percentage. Choose it at the till when completing a sale."),
    (r"discount", "Discounts, then Add discount: enter the name, percentage and the dates it applies."),
    (r"password", "Change password in the account menu. Use something long that you do not use anywhere else."),
    (r"backup", "Backups (administrator page): see the latest backup and start one now. Automatic backups run on a schedule, "
                "and if email is unavailable they wait and send when the internet returns."),
    (r"voice|microphone|\bmic\b|speak", "Click the Voice button (or press Alt+Shift+K for the command box) and say what you want, for "
                                        "example \"go to inventory\" or \"add two soap\". Say \"help\" to hear everything you can say."),
    (r"nickname|alias", "Voice nicknames: link a local name or nickname to a product so you can say it at the till."),
    (r"activity|audit|who did", "Activity log shows who did what in your business: sales, refunds, stock changes and sign-ins. "
                                "Managers can search, filter by date and export it to CSV."),
    (r"sell|sale|checkout|till|point of sale|\bpos\b|cart", "Open Point of sale, tap products to add them, open the cart (View cart), choose the customer "
                                                            "and payment method, then Complete sale (shortcut F2). A receipt opens on a new tab."),
]
_HOW = re.compile(r"\b(how (do|can|should|would|to)|how do you|where (do|can|is|are)|steps? (to|for)|show me how|guide me|"
                  r"help me (to )?(add|create|record|make|set|find|print|sell|refund)|what is the way to)\b")


def how_to(q):
    if not _HOW.search(q):
        return None
    for pattern, text in HOWTO:
        if re.search(pattern, q):
            return text
    return None


# ---------------------------------------------------------------- data topics
def _profit(business, q):
    from sales.models import SaleItem
    start, end, label = parse_period(q)
    sales = sales_between(business, start, end)
    items = SaleItem.objects.filter(sale__in=sales)
    profit = items.aggregate(t=Sum("profit"))["t"] or Decimal("0")
    revenue = sales.aggregate(t=Sum("total"))["t"] or Decimal("0")
    margin = f" ({profit / revenue * 100:.1f}% of sales)" if revenue else ""
    return (f"{label} profit: {money(profit)}{margin}\n\nFrom {sales.count():,} completed sale(s) worth {money(revenue)}. "
            f"Profit is selling price minus cost price on the items sold.")


def _refunds(business, q):
    from sales.models import Sale
    start, end, label = parse_period(q)
    qs = Sale.objects.filter(business=business, status__in=["Refunded", "Partially Refunded"])
    lo, hi = bounds(start, end)
    if lo:
        qs = qs.filter(created_at__gte=lo, created_at__lt=hi)
    full, part = qs.filter(status="Refunded"), qs.filter(status="Partially Refunded")
    return (f"{label} refunds\n\n• Fully refunded sales: {full.count():,} (worth {money(full.aggregate(t=Sum('total'))['t'])})\n"
            f"• Partly refunded sales: {part.count():,} (worth {money(part.aggregate(t=Sum('total'))['t'])})\n\n"
            f"These are sales made in the period that were later refunded.")


def _payment_methods(business, q):
    start, end, label = parse_period(q)
    rows = sales_between(business, start, end).values("payment_method").annotate(t=Sum("total")).order_by("-t")
    if not rows:
        return f"{label}: no completed sales, so there is no payment breakdown."
    return f"{label} sales by payment method\n\n" + "\n".join(f"• {r['payment_method'] or 'Not recorded'}: {money(r['t'])}" for r in rows)


def _top_customers(business, q):
    start, end, label = parse_period(q, default="all")
    rows = (sales_between(business, start, end).filter(customer__isnull=False)
            .values("customer__full_name").annotate(t=Sum("total")).order_by("-t")[:5])
    if not rows:
        return "No completed sales are linked to a customer yet."
    return f"Top customers ({label.lower()})\n\n" + "\n".join(f"{i}. {r['customer__full_name']}: {money(r['t'])}" for i, r in enumerate(rows, 1))


def _customers(business, q):
    from sales.models import Customer
    qs = Customer.objects.filter(business=business)
    if re.search(r"how many|number of|count", q):
        return f"You have {qs.count():,} customer(s) recorded."
    rows = qs.order_by("-id")[:10]
    if not rows:
        return "No customers have been recorded yet."
    return "Latest customers\n\n" + "\n".join(f"• {c.full_name}" + (f" ({c.phone})" if c.phone else "") for c in rows)


def _suppliers(business, q):
    from inventory.models import Supplier
    qs = Supplier.objects.filter(business=business, is_active=True).order_by("name")
    if re.search(r"how many|number of|count", q):
        return f"You have {qs.count():,} active supplier(s)."
    if not qs.exists():
        return "No suppliers have been added yet."
    return "Active suppliers\n\n" + "\n".join(f"• {s.name}" + (f" ({s.phone})" if s.phone else "") for s in qs[:25])


def _owed(business, q):
    from inventory.models import Purchase
    owed = ExpressionWrapper(F("total_cost") - F("paid_amount"), output_field=DecimalField(max_digits=14, decimal_places=2))
    qs = (Purchase.objects.filter(business=business, payment_status__in=["pending", "partial"])
          .exclude(status__in=["draft", "cancelled"]))
    total = qs.aggregate(t=Sum(owed))["t"] or Decimal("0")
    if total <= 0:
        return "You do not owe any supplier on recorded purchases."
    rows = qs.values("supplier__name").annotate(t=Sum(owed)).order_by("-t")[:5]
    return (f"You owe suppliers {money(total)} on unpaid or part-paid purchases.\n\n"
            + "\n".join(f"• {r['supplier__name']}: {money(r['t'])}" for r in rows))


def _purchase_orders(business, q, manager):
    from inventory.models import PurchaseOrder
    open_pos = PurchaseOrder.objects.filter(business=business, status__in=["draft", "issued", "partially_received"])
    counts = {s: open_pos.filter(status=s).count() for s in ("draft", "issued", "partially_received")}
    text = (f"Open purchase orders: {open_pos.count():,}\n\n• Draft: {counts['draft']}\n• Issued (waiting for goods): "
            f"{counts['issued']}\n• Partly received: {counts['partially_received']}")
    if manager and open_pos.exists():
        text += "\n\n" + "\n".join(
            f"• {po.reference_number} - {po.supplier.name} ({po.get_status_display()})"
            + (f", expected {po.expected_date:%d %b}" if po.expected_date else "")
            for po in open_pos.select_related("supplier").order_by("expected_date", "-id")[:10])
    return text


def _recent_purchases(business, q):
    from inventory.models import Purchase
    rows = Purchase.objects.filter(business=business).select_related("supplier").order_by("-id")[:8]
    if not rows:
        return "No purchases have been recorded yet."
    return "Latest purchases\n\n" + "\n".join(
        f"• {p.reference_number} - {p.supplier.name}: {money(p.total_cost)} ({p.get_payment_status_display()})" for p in rows)


def _expiry(business, q):
    from inventory.models import ProductBatch
    today = timezone.localdate()
    cutoff = today + timedelta(days=30)
    base = ProductBatch.objects.filter(business=business, status="active", quantity__gt=0)
    if not base.exists():
        return "No expiry batches are being tracked yet. Add them under Expiry tracking."
    rows = base.filter(expiry_date__lte=cutoff).select_related("product").order_by("expiry_date")
    if not rows.exists():
        return "No tracked batches are expired or expiring within the next 30 days."
    lines = []
    for b in rows[:15]:
        days = (b.expiry_date - today).days
        when = f"expired {-days} day(s) ago" if days < 0 else "expires today" if days == 0 else f"expires in {days} day(s) ({b.expiry_date:%d %b})"
        lines.append(f"• {b.product.product_name} (batch {b.batch_number}): {b.quantity} unit(s), {when}")
    extra = f"\n\nShowing 15 of {rows.count()} batches." if rows.count() > 15 else ""
    return "Expired and expiring within 30 days\n\n" + "\n".join(lines) + extra


def _staff(business, q):
    from accounts.models import StaffProfile
    rows = StaffProfile.objects.filter(business=business, is_active=True).select_related("staff")
    if re.search(r"how many|number of|count", q):
        by_role = {}
        for r in rows:
            by_role[r.role_type or "No role"] = by_role.get(r.role_type or "No role", 0) + 1
        return f"You have {rows.count()} active staff member(s)." + (
            "\n\n" + "\n".join(f"• {k}: {v}" for k, v in sorted(by_role.items())) if by_role else "")
    return "Active staff\n\n" + "\n".join(f"• {r.staff.get_full_name() or r.staff.username} - {r.role_type or 'No role'}" for r in rows[:25])


def _warehouses(business, q):
    from inventory.models import StockTransfer, Warehouse
    whs = Warehouse.objects.filter(business=business, is_active=True).order_by("-is_default", "name")
    moving = StockTransfer.objects.filter(business=business, status__in=["draft", "in_transit"])
    lines = [f"• {w.name}" + (" (default)" if w.is_default else "") + (f" - {w.location}" if w.location else "") for w in whs[:15]]
    return ("Warehouses\n\n" + ("\n".join(lines) if lines else "No warehouses have been added yet.")
            + f"\n\nStock transfers in progress: {moving.filter(status='in_transit').count()} in transit, "
              f"{moving.filter(status='draft').count()} draft.")


def _taxes_discounts(business, q):
    from sales.models import Discount, Tax
    today = timezone.localdate()
    out = []
    if "discount" not in q or "tax" in q:
        taxes = Tax.objects.filter(business=business, active=True).order_by("name")
        out.append("Active taxes\n" + ("\n".join(f"• {t.name}: {t.tax_percentage:g}%" for t in taxes) if taxes else "• None set up"))
    if "tax" not in q or "discount" in q:
        ds = Discount.objects.filter(business=business, active=True, start_date__lte=today, end_date__gte=today).order_by("name")
        out.append("Discounts running today\n" + ("\n".join(f"• {d.name}: {d.percentage:g}% (until {d.end_date:%d %b})" for d in ds) if ds else "• None running"))
    return "\n\n".join(out)


def _stock_movements(business, q):
    from inventory.models import InventoryStockHistory
    rows = InventoryStockHistory.objects.filter(business=business).select_related("inventory").order_by("-created_at")[:10]
    if not rows:
        return "No stock movements have been recorded yet."
    return "Latest stock movements\n\n" + "\n".join(
        f"• {r.inventory.product_name if r.inventory else 'Deleted product'}: {r.quantity:+d} ({r.get_action_type_display()}), "
        f"{r.previous_stock} to {r.new_stock} on {timezone.localtime(r.created_at):%d %b}" for r in rows)


def _activity(business, q):
    from accounts.models import AuditLog
    rows = (AuditLog.objects.filter(user__staffprofile__business=business).select_related("user").distinct().order_by("-created_at", "-id")[:10])
    if not rows:
        return "No activity has been recorded yet."
    return "Latest activity\n\n" + "\n".join(
        f"• {timezone.localtime(r.created_at):%d %b %H:%M} - {r.user.get_username() if r.user else '-'}: {r.action}" for r in rows)


def _summary(business, q):
    from inventory.models import Inventory, ProductBatch
    from sales.models import SaleItem
    from django.db.models import F as _F
    today = timezone.localdate()
    sales = sales_between(business, today, today)
    revenue = sales.aggregate(t=Sum("total"))["t"] or Decimal("0")
    profit = SaleItem.objects.filter(sale__in=sales).aggregate(t=Sum("profit"))["t"] or Decimal("0")
    inv = Inventory.objects.filter(business=business)
    low = inv.filter(stock_quantity__gt=0, stock_quantity__lte=_F("minimum_stock")).count()
    out = inv.filter(stock_quantity__lte=0).count()
    expiring = ProductBatch.objects.filter(business=business, status="active", quantity__gt=0,
                                           expiry_date__lte=today + timedelta(days=30)).count()
    return (f"Today at a glance\n\n• Sales: {money(revenue)} from {sales.count():,} sale(s)\n• Profit: {money(profit)}\n"
            f"• Low stock: {low} product(s); out of stock: {out}\n• Batches expired or expiring within 30 days: {expiring}")


# (pattern, handler, sensitive, takes_manager_flag)
TOPICS = [
    (r"\bprofit|\bmargin|\bearnings?\b", _profit, True, False),
    (r"\brefund", _refunds, True, False),
    (r"payment method|mobile money|cash (vs|versus|or)|how do customers pay|sales by (cash|payment)|paid (by|with)", _payment_methods, True, False),
    (r"(top|best|biggest|highest|main) (paying )?customers?", _top_customers, True, False),
    (r"\bowe\b.*supplier|supplier.*\b(balance|owed|owing)|unpaid (purchase|supplier)|outstanding (purchase|supplier|payment)|payables?", _owed, True, False),
    (r"(recent|latest|last|new) purchases?", _recent_purchases, True, False),
    (r"purchase orders?|\bpos? (pending|open)|pending po|open po", _purchase_orders, False, True),
    (r"\bexpir|expiring|use[- ]by|best before|shelf life", _expiry, False, False),
    (r"(how many|number of|list|show|latest|recent|new|my|our|all)\b.*\bcustomers?\b|\bcustomer (count|list)\b", _customers, False, False),
    (r"(how many|number of|list|show|my|our|all)\b.*\bsuppliers?\b|\bsupplier (count|list)\b|\bvendors?\b", _suppliers, True, False),
    (r"(how many|number of|list|show|my|our|all)\b.*\b(staff|employees|workers|team|cashiers)\b|\bstaff (count|list)\b", _staff, True, False),
    (r"warehouses?|stock transfers?|\btransfers?\b", _warehouses, False, False),
    (r"\btax(es)?\b|\bvat\b|discounts?|promotions?|promos?", _taxes_discounts, False, False),
    (r"stock movements?|stock history|inventory history|recent restocks?|recently restocked|what was restocked", _stock_movements, True, False),
    (r"recent activity|activity log|audit|who did what|what happened|latest activity", _activity, True, False),
    (r"^(?:give me |show me |what(?:'s| is) |tell me )?(?:a |the |my |our )?(?:business |daily |today'?s? )?(?:summary|overview|snapshot|at a glance)$", _summary, True, False),
]


def answer_more(business, q, is_manager):
    """The how-to text or data answer for a question, or None when it needs general reasoning."""
    help_text = how_to(q)
    if help_text:
        return help_text
    for pattern, handler, sensitive, wants_flag in TOPICS:
        if re.search(pattern, q):
            if sensitive and not is_manager:
                return REFUSAL
            return handler(business, q, is_manager) if wants_flag else handler(business, q)
    return None
