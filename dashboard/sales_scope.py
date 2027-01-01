"""One definition of "a sale that counts" for every chart, KPI, insight and forecast.

* Completed and Partially Refunded sales count (the till and the Sales History already treat them as sales);
  Pro-forma invoices (nothing sold) and fully Refunded sales do not.
* A refund already lowers ``Sale.total`` to what remains, so sale-level totals are net as they stand;
  line-level figures use ``remaining_quantity`` / ``remaining_total`` / ``remaining_profit``.
* Days are the business's local days (settings.TIME_ZONE), the same days Sales History shows.
"""
import datetime
from decimal import Decimal

from django.db.models import Sum
from django.utils import timezone

COUNTED = ("Completed", "Partially Refunded")


def local_today():
    return timezone.localdate()


def local_day(moment):
    return timezone.localtime(moment).date()


def net_profit(item_qs):
    """Profit of the given SaleItems after refunds. Untouched lines are summed in the database; the few refunded ones in Python."""
    plain = item_qs.filter(refunded_quantity=0).aggregate(t=Sum("profit"))["t"] or Decimal("0.00")
    refunded = sum((i.remaining_profit for i in item_qs.filter(refunded_quantity__gt=0)), Decimal("0.00"))
    return plain + refunded


def day_start(day):
    """Midnight at the start of a local ``day`` as an aware datetime."""
    return timezone.make_aware(datetime.datetime.combine(day, datetime.time.min))


def day_range(field, first_day, last_day):
    """Same as ``day_window`` for any date-time column (``received_at``, ``date_joined``...): filter kwargs for
    ``field`` between two local days, both included, without the ``__date`` lookup."""
    window = day_window(first_day, last_day)
    return {f"{field}__gte": window["created_at__gte"], f"{field}__lt": window["created_at__lt"]}


def day_window(first_day, last_day):
    """Filter kwargs for ``created_at`` between two local days (both included).

    Plain date-time comparisons instead of the ``__date`` lookup: that lookup is slow (no index) and on some databases
    (MySQL without time-zone tables) silently matches nothing, which blanks every chart while simple totals still work.
    """
    return {"created_at__gte": day_start(first_day), "created_at__lt": day_start(last_day + datetime.timedelta(days=1))}
