"""Dashboard charts, KPIs and the profit chart agree with the till - including refunds, pro-formas and local days."""
import datetime
from decimal import Decimal
from unittest import mock

from django.db import models as dj_models
from django.test import TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from sales.models import Sale, SaleItem

from .helpers import PASSWORD, make_product, make_tenant


class Base(TestCase):
    def setUp(self):
        self.user, self.business = make_tenant("dash")
        self.soap = make_product(self.business, "Soap", stock=50, price="10.00")
        self.client.login(username=self.user.username, password=PASSWORD)

    def sell(self, qty=2, sale_type="Completed"):
        self.client.post(reverse("sales"), {"payment_method": "Cash", "amount_paid": "500", "sale_type": sale_type,
                                            "product_id": [str(self.soap.pk)], "quantity": [str(qty)]})
        return Sale.objects.filter(business=self.business).order_by("-id").first()

    def api(self, name):
        r = self.client.get(reverse(name) + "?period=7days")
        self.assertEqual(r.status_code, 200)
        return r.json()

    def refund(self, sale, qty):
        line = SaleItem.objects.get(sale=sale)
        self.client.post(reverse("refund_sale", args=[sale.pk]), {"items": [line.pk], f"qty_{line.pk}": str(qty), "reason": "x"})


class TodaysSaleShowsEverywhere(Base):
    def test_a_sale_made_today_is_in_every_chart_and_tile(self):
        self.sell(2)
        self.assertEqual(self.api("sales-chart")["data"][-1], 20.0)
        top = self.api("top-products")
        self.assertEqual((top["labels"], top["data"], top["revenue"]), (["Soap"], [2], [20.0]))
        profit = self.api("profit-analytics")
        self.assertEqual(profit["revenue"][-1], 20.0)
        self.assertEqual(profit["total_profit"], profit["profit"][-1])
        kpi = self.client.get("/api/dashboard/").json()
        self.assertEqual((kpi["total_revenue"], kpi["weekly_sales"], kpi["total_sales"]), (20.0, 20.0, 1))


class RefundsStayInTheNumbers(Base):
    def test_partly_refunded_sale_still_counts_for_what_remains(self):
        sale = self.sell(4)                         # 40.00
        self.refund(sale, 1)                        # 30.00 left
        sale.refresh_from_db()
        self.assertEqual(sale.status, "Partially Refunded")
        self.assertEqual(self.api("sales-chart")["data"][-1], 30.0)
        top = self.api("top-products")
        self.assertEqual((top["data"], top["revenue"]), ([3], [30.0]))
        profit = self.api("profit-analytics")
        self.assertEqual(profit["revenue"][-1], 30.0)
        kpi = self.client.get("/api/dashboard/").json()
        self.assertEqual((kpi["total_revenue"], kpi["total_sales"]), (30.0, 1))

    def test_fully_refunded_sale_drops_out(self):
        sale = self.sell(2)
        self.refund(sale, 2)
        self.assertEqual(self.api("sales-chart")["data"][-1], 0.0)
        self.assertEqual(self.api("top-products")["labels"], [])
        self.assertEqual(self.api("profit-analytics")["revenue"][-1], 0.0)


class ProformaIsNotRevenue(Base):
    def test_proforma_invoices_never_reach_any_chart(self):
        self.sell(5, "Proforma")
        self.assertEqual(self.api("sales-chart")["data"][-1], 0.0)
        self.assertEqual(self.api("top-products")["labels"], [])
        profit = self.api("profit-analytics")
        self.assertEqual((profit["revenue"][-1], profit["total_profit"]), (0.0, 0.0))
        self.assertEqual(self.client.get("/api/dashboard/").json()["total_revenue"], 0.0)


@override_settings(TIME_ZONE="Pacific/Auckland")        # UTC+13: late evening UTC is already tomorrow locally
class LocalDaysTests(Base):
    def test_sale_after_utc_midnight_but_today_locally_is_on_todays_bar(self):
        moment = datetime.datetime(2026, 12, 25, 22, 30, tzinfo=datetime.timezone.utc)      # 26 Dec 11:30 in Auckland
        with mock.patch("django.utils.timezone.now", return_value=moment):
            self.sell(3)
            chart = self.api("sales-chart")
            self.assertEqual(chart["data"][-1], 30.0)
            self.assertEqual(chart["labels"][-1], "Sat")                                   # 26 Dec 2026 is a Saturday
            self.assertEqual(self.api("profit-analytics")["revenue"][-1], 30.0)
            self.assertEqual(self.api("top-products")["data"], [3])


class NoDateLookupTests(Base):
    """The ``__date`` lookup blanks every chart on databases without time-zone support (e.g. MySQL without tz tables)."""

    def test_chart_queries_use_plain_datetime_ranges(self):
        from django.db import connection
        from django.test.utils import CaptureQueriesContext
        self.sell(2)
        with CaptureQueriesContext(connection) as ctx:
            for name in ("sales-chart", "top-products", "profit-analytics", "ai-insights"):
                self.api(name)
            self.client.get("/api/sales-forecast/")
        sql = " ".join(q["sql"].lower() for q in ctx.captured_queries if "sales_sale" in q["sql"].lower())
        self.assertIn("created_at", sql)
        for marker in ("django_datetime_cast_date", "::date", "date(", "cast(", "convert_tz"):
            self.assertNotIn(marker, sql.replace('"sales_sale"."created_at" >=', ""), marker)


class BusinessAlertsNeverBreakTheDashboard(Base):
    """The widget writes to the database on every load; a database problem must not turn into an error page."""

    def alerts(self):
        r = self.client.get("/api/business-alerts/")
        self.assertEqual(r.status_code, 200)
        return r.json()["alerts"]

    def test_normal_alerts(self):
        self.soap.stock_quantity = 3
        self.soap.save()
        titles = [a["title"] for a in self.alerts()]
        self.assertIn("Low Stock Warning", titles)
        self.assertEqual(titles, [a["title"] for a in self.alerts()], "reloading must not duplicate alerts")

    def test_a_failing_save_still_shows_the_alerts(self):
        from dashboard.models import BusinessAlert
        self.soap.stock_quantity = 0
        self.soap.save()
        with mock.patch.object(BusinessAlert.objects, "bulk_create", side_effect=RuntimeError("db is unhappy")), \
                self.assertLogs("dashboard.services.alerts", "ERROR"):
            alerts = self.alerts()
        self.assertIn("Out of Stock Alert", [a["title"] for a in alerts])

    def test_even_if_alerts_cannot_be_worked_out_the_page_gets_an_empty_list(self):
        with mock.patch("dashboard.views.compute_alerts", side_effect=RuntimeError("boom")), \
                mock.patch("dashboard.views.generate_business_alerts", return_value=False):
            self.assertEqual(self.alerts(), [])

    def test_callers_that_refresh_alerts_are_not_broken_by_a_failure(self):
        from dashboard.services.alerts import generate_business_alerts
        from dashboard.models import BusinessAlert
        with mock.patch.object(BusinessAlert.objects, "bulk_create", side_effect=RuntimeError("x")), \
                self.assertLogs("dashboard.services.alerts", "ERROR"):
            self.assertFalse(generate_business_alerts(self.business))


class StockWindowApiTests(TestCase):
    def setUp(self):
        from .helpers import PASSWORD, make_product, make_tenant
        self.user, self.business = make_tenant("stockwin")
        make_product(self.business, "Alpha", stock=4)
        make_product(self.business, "Bravo", stock=1)
        make_product(self.business, "Charlie", stock=0)
        make_product(self.business, "Plenty", stock=50)
        self.client.login(username=self.user.username, password=PASSWORD)

    def get(self, kind):
        from django.urls import reverse
        return self.client.get(reverse("inventory-modal"), {"type": kind}).json()

    def test_low_and_out_lists_match_the_cards_and_are_sorted(self):
        low, out = self.get("low"), self.get("out")
        self.assertEqual([i["product_name"] for i in low], ["Bravo", "Alpha"])
        self.assertEqual([i["product_name"] for i in out], ["Charlie"])
        self.assertEqual(out[0]["status"], "out")
        self.assertTrue(low[0]["restock_url"].startswith("/inventory/restock_inventory/"))

    def test_other_businesses_products_are_never_listed(self):
        from .helpers import make_product, make_tenant
        other_user, other = make_tenant("stockwin2")
        make_product(other, "Theirs", stock=1)
        self.assertNotIn("Theirs", [i["product_name"] for i in self.get("low")])
