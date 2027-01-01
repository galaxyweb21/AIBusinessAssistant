"""What customers owe: one rule, used by the Debtors page, the statements, the till and the credit-limit check.

A customer owes the part of each sale that was not paid at the till (total - amount paid, for completed and
partly-refunded sales), minus the payments they made later. Nothing is stored: the figure is always worked out
from the sales and the payments, so it cannot drift out of step with them.
"""
from collections import defaultdict
from decimal import Decimal

from django.db.models import DecimalField, ExpressionWrapper, F, Max, Min, Sum

from .models import CustomerPayment, Sale

ZERO = Decimal("0.00")
COUNTED = ("Completed", "Partially Refunded")
_OWED = ExpressionWrapper(F("total") - F("amount_paid"), output_field=DecimalField(max_digits=14, decimal_places=2))


def _money(value):
    return (value or ZERO).quantize(Decimal("0.01"))


def unpaid_sales(business, customer=None):
    qs = Sale.objects.filter(business=business, status__in=COUNTED, customer__isnull=False, amount_paid__lt=F("total"))
    return qs.filter(customer=customer) if customer is not None else qs


def balance(customer):
    """Owed right now (negative = the customer has paid more than they owed)."""
    owed = unpaid_sales(customer.business, customer).aggregate(t=Sum(_OWED))["t"]
    paid = CustomerPayment.objects.filter(customer=customer).aggregate(t=Sum("amount"))["t"]
    return _money(owed) - _money(paid)


def debtors(business, search=""):
    """[{customer, owed, since, open_sales, last_payment}] for everyone who owes something, biggest debt first."""
    owed_rows = (unpaid_sales(business).values("customer")
                 .annotate(owed=Sum(_OWED), since=Min("created_at")))
    paid = dict(CustomerPayment.objects.filter(business=business).values_list("customer").annotate(t=Sum("amount")))
    last = dict(CustomerPayment.objects.filter(business=business).values_list("customer").annotate(m=Max("created_at")))
    counts = defaultdict(int)
    for cid in unpaid_sales(business).values_list("customer", flat=True):
        counts[cid] += 1
    from .models import Customer
    people = {c.pk: c for c in Customer.objects.filter(business=business)}
    rows = []
    for row in owed_rows:
        customer = people.get(row["customer"])
        if not customer:
            continue
        if search and search.lower() not in (customer.full_name + " " + (customer.phone or "")).lower():
            continue
        owed = _money(row["owed"]) - _money(paid.get(row["customer"]))
        if owed > 0:
            rows.append({"customer": customer, "owed": owed, "since": row["since"], "open_sales": counts[row["customer"]],
                         "last_payment": last.get(row["customer"])})
    rows.sort(key=lambda r: r["owed"], reverse=True)
    return rows


def statement(customer):
    """Newest-last ledger: every unpaid part of a sale and every payment, with the running balance."""
    entries = []
    for sale in unpaid_sales(customer.business, customer):
        entries.append({"when": sale.created_at, "kind": "sale", "sale": sale, "debit": _money(sale.total - sale.amount_paid),
                        "credit": ZERO})
    for pay in CustomerPayment.objects.filter(customer=customer).select_related("received_by"):
        entries.append({"when": pay.created_at, "kind": "payment", "payment": pay, "debit": ZERO, "credit": _money(pay.amount)})
    entries.sort(key=lambda e: e["when"])
    running = ZERO
    for e in entries:
        running += e["debit"] - e["credit"]
        e["running"] = running
    return entries


def over_limit(customer, new_owed):
    """True when owing ``new_owed`` more would take this customer past their credit limit (no limit = never)."""
    limit = customer.credit_limit
    if limit is None:
        return False
    return balance(customer) + _money(new_owed) > limit
