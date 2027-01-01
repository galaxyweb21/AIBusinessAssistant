from dashboard.sales_scope import COUNTED
import logging
from decimal import Decimal
from datetime import timedelta

from django.db import transaction
from django.utils import timezone
from django.db.models import Sum
from django.db.models.functions import Coalesce

from sales.models import Sale
from inventory.models import Inventory
from dashboard.models import BusinessAlert


log = logging.getLogger(__name__)

DYNAMIC_TITLES = [
    "Low Stock Warning",
    "Out of Stock Alert",
    "Revenue Drop Detected",
    "Strong Sales Performance",
]


def compute_alerts(business):
    """The alerts that apply right now, as (title, message, type) tuples. Reads only - nothing is written."""
    today = timezone.now()
    last_7_days = today - timedelta(days=6)
    previous_7_days = today - timedelta(days=13)
    found = []

    def revenue(start, end):
        return Sale.objects.filter(
            business=business, status__in=COUNTED, created_at__range=[start, end]
        ).aggregate(total=Coalesce(Sum("total"), Decimal("0.00")))["total"] or Decimal("0.00")

    recent_revenue = revenue(last_7_days, today)
    previous_revenue = revenue(previous_7_days, last_7_days)

    if previous_revenue > 0:
        change = ((recent_revenue - previous_revenue) / previous_revenue) * 100
        if change < -20:
            found.append(("Revenue Drop Detected",
                          f"Revenue dropped by {abs(round(change, 1))}% compared to last week.", "danger"))

    for item in Inventory.objects.filter(business=business, stock_quantity__gt=0, stock_quantity__lte=5):
        found.append(("Low Stock Warning", f"{item.product_name} is running low ({item.stock_quantity} left)", "warning"))

    for item in Inventory.objects.filter(business=business, stock_quantity__lte=0):
        found.append(("Out of Stock Alert", f"{item.product_name} is OUT OF STOCK", "danger"))

    if recent_revenue > previous_revenue and recent_revenue > 0:
        found.append(("Strong Sales Performance", "Sales improved compared to last week.", "success"))
    return found


def generate_business_alerts(business):
    """Refresh the saved alerts. Best effort: a database problem is logged and never breaks the page that called it."""
    try:
        found = compute_alerts(business)
        with transaction.atomic():           # nested = a savepoint, so a failure cannot poison a caller's transaction
            BusinessAlert.objects.filter(business=business, title__in=DYNAMIC_TITLES).delete()
            BusinessAlert.objects.bulk_create([
                BusinessAlert(business=business, title=t[:255], message=m, alert_type=a) for t, m, a in found
            ])
        return True
    except Exception:  # noqa: BLE001
        log.exception("Business alerts could not be saved for business %s", getattr(business, "pk", "?"))
        return False
