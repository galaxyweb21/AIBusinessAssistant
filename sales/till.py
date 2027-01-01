"""What the till should hold: one rule, used by the close page and by the tests.

Money kept from a sale = the smaller of what the customer paid and what the sale is worth now (so change given back,
and the refunded part of a partly-refunded sale, are not counted). Refunds made in the period against sales from an
earlier period are taken off the method the sale was paid with.
"""
from decimal import Decimal

from django.utils import timezone

from .models import CustomerPayment, Expense, Refund, Sale, TillClosing

METHODS = [m for m, _ in Sale.PAYMENT_METHODS]
COUNTED = ("Completed", "Partially Refunded")
ZERO = Decimal("0.00")


def period_start_for(business, now=None):
    last = TillClosing.objects.filter(business=business).order_by("-period_end").first()
    if last:
        return last.period_end
    now = now or timezone.now()
    local = timezone.localtime(now)
    return local.replace(hour=0, minute=0, second=0, microsecond=0)


def expected_by_method(business, start, end):
    """-> {method: (sales_count, expected)} for every method (zero rows kept so the page always lists all four)."""
    result = {m: [0, ZERO] for m in METHODS}
    sales = Sale.objects.filter(business=business, status__in=COUNTED, created_at__gte=start, created_at__lt=end)
    for method, paid, total in sales.values_list("payment_method", "amount_paid", "total"):
        row = result.setdefault(method or "Cash", [0, ZERO])
        row[0] += 1
        row[1] += max(ZERO, min(paid, total))
    # refunds in this period on sales made before it (sales made inside it are already net)
    refunds = (Refund.objects.filter(business=business, created_at__gte=start, created_at__lt=end, sale__created_at__lt=start)
               .select_related("sale").prefetch_related("items"))
    for refund in refunds:
        sale = refund.sale
        value = sum((i.quantity * i.unit_price for i in refund.items.all()), ZERO)
        if sale.subtotal and sale.subtotal > 0:
            value = value * (sale.total / sale.subtotal)
        row = result.setdefault(sale.payment_method or "Cash", [0, ZERO])
        row[1] -= value.quantize(Decimal("0.01"))
    # money customers paid later towards what they owed goes into the drawer / account it was paid with
    for method, amount in CustomerPayment.objects.filter(business=business, created_at__gte=start, created_at__lt=end
                                                         ).values_list("payment_method", "amount"):
        result.setdefault(method or "Cash", [0, ZERO])[1] += amount
    # cash taken out of the drawer to pay expenses is no longer in it
    paid_out = sum((x.amount for x in Expense.objects.filter(business=business, from_till=True, created_at__gte=start,
                                                             created_at__lt=end)), ZERO)
    if paid_out:
        row = result.setdefault("Cash", [0, ZERO])
        row[1] -= paid_out
    return {m: (n, e.quantize(Decimal("0.01"))) for m, (n, e) in result.items()}
