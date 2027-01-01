"""Sales summary for a date range: takings by tax, payment method and category, plus a day-by-day line.

Uses the same rule as the dashboard for what counts (dashboard.sales_scope) and works in Python over the rows,
so the figures are identical on every database.
"""
import datetime
from collections import defaultdict
from decimal import Decimal

from dashboard.sales_scope import COUNTED, day_window

from .models import Sale, SaleItem

ZERO = Decimal("0.00")
MAX_DAYS = 366


def parse_range(first_raw, last_raw, today):
    def parse(raw, default):
        try:
            return datetime.date.fromisoformat((raw or "").strip())
        except ValueError:
            return default

    first = parse(first_raw, today.replace(day=1))
    last = parse(last_raw, today)
    if first > last:
        first, last = last, first
    if (last - first).days >= MAX_DAYS:
        first = last - datetime.timedelta(days=MAX_DAYS - 1)
    return first, last


def build(business, first, last):
    sales = list(Sale.objects.filter(business=business, status__in=COUNTED, **day_window(first, last))
                 .select_related("tax").prefetch_related("charges").order_by("created_at"))
    ids = [s.pk for s in sales]
    by_tax = defaultdict(lambda: {"sales": 0, "base": ZERO, "tax": ZERO})
    by_method = defaultdict(lambda: {"sales": 0, "total": ZERO})
    by_day = defaultdict(lambda: {"sales": 0, "total": ZERO})
    totals = {"sales": len(sales), "subtotal": ZERO, "discount": ZERO, "tax": ZERO, "total": ZERO, "profit": ZERO}
    from django.utils import timezone
    for s in sales:
        tax_lines = [c for c in s.charges.all() if c.kind == "tax"]
        if tax_lines:               # one row per tax, so VAT and a levy on the same sale are reported separately
            for c in tax_lines:
                row = by_tax[c.name]
                row["sales"] += 1
                row["base"] += (c.amount * 100 / c.percentage).quantize(Decimal("0.01")) if c.percentage else s.subtotal
                row["tax"] += c.amount
        else:
            key = s.tax.name if s.tax_id and s.tax else ("No tax" if not s.tax_amount else "Tax (rate since removed)")
            row = by_tax[key]
            row["sales"] += 1
            row["base"] += s.subtotal
            row["tax"] += s.tax_amount
        m = by_method[s.payment_method or "Cash"]
        m["sales"] += 1
        m["total"] += s.total
        d = by_day[timezone.localtime(s.created_at).date()]
        d["sales"] += 1
        d["total"] += s.total
        totals["subtotal"] += s.subtotal
        totals["discount"] += s.discount_amount
        totals["tax"] += s.tax_amount
        totals["total"] += s.total

    by_category = defaultdict(lambda: {"units": 0, "revenue": ZERO, "profit": ZERO})
    for item in SaleItem.objects.filter(sale_id__in=ids).select_related("product__category", "sale"):
        qty = item.remaining_quantity
        if not qty:
            continue
        cat = item.product.category.name if item.product and item.product.category_id else "Uncategorised"
        row = by_category[cat]
        row["units"] += qty
        row["revenue"] += item.remaining_total
        row["profit"] += item.remaining_profit
        totals["profit"] += item.remaining_profit

    from .models import Expense
    spent = defaultdict(lambda: ZERO)
    for exp in Expense.objects.filter(business=business, date__gte=first, date__lte=last).select_related("category"):
        spent[exp.category.name if exp.category_id else "Uncategorised"] += exp.amount
    expense_total = sum(spent.values(), ZERO)
    totals["expenses"] = expense_total
    totals["net_profit"] = totals["profit"] - expense_total

    def rows(d, order):
        return sorted(({"name": k, **v} for k, v in d.items()), key=order)

    return {
        "first": first, "last": last, "totals": totals,
        "by_tax": rows(by_tax, lambda r: r["name"]),
        "by_method": rows(by_method, lambda r: -r["total"]),
        "by_category": rows(by_category, lambda r: -r["revenue"]),
        "by_day": [{"day": k, **v} for k, v in sorted(by_day.items())],
        "by_expense": sorted(({"name": k, "amount": v} for k, v in spent.items()), key=lambda r: -r["amount"]),
    }
