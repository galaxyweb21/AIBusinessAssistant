"""Scale guards: the hot queries use an index, and the busiest pages do not issue a query per row."""
from django.db import connection
from django.test import TestCase
from django.test.utils import CaptureQueriesContext
from django.urls import reverse

from dashboard.sales_scope import COUNTED, day_window
from sales.models import Refund, Sale

from .helpers import PASSWORD, make_product, make_tenant


class Base(TestCase):
    def setUp(self):
        self.user, self.business = make_tenant("perf")
        self.soap = make_product(self.business, "Soap", stock=500, cost="2.00", price="10.00")
        self.client.login(username=self.user.username, password=PASSWORD)

    def sell(self, n):
        for _ in range(n):
            self.client.post(reverse("sales"), {"payment_method": "Cash", "amount_paid": "100", "sale_type": "Completed",
                                                "product_id": [str(self.soap.pk)], "quantity": ["1"]})

    def queries(self, name):
        with CaptureQueriesContext(connection) as ctx:
            self.assertEqual(self.client.get(reverse(name)).status_code, 200)
        return len(ctx)


class IndexUseTests(Base):
    def plan(self, qs):
        sql, params = qs.query.sql_with_params()
        with connection.cursor() as c:
            c.execute("EXPLAIN QUERY PLAN " + sql, params)
            return " ".join(str(r[-1]) for r in c.fetchall())

    def test_the_dashboard_style_sale_query_uses_an_index(self):
        import datetime
        d = datetime.date.today()
        qs = Sale.objects.filter(business=self.business, status__in=COUNTED, **day_window(d, d))
        self.assertRegex(self.plan(qs), r"sale_biz_(status_)?created_idx")

    def test_refund_by_period_uses_an_index(self):
        qs = Refund.objects.filter(business=self.business, created_at__gte="2026-01-01")
        self.assertIn("refund_biz_created_idx", self.plan(qs))


class NoQueryPerRowTests(Base):
    def test_sales_history_query_count_does_not_grow_with_sales(self):
        self.sell(2)
        few = self.queries("view_sales")
        self.sell(12)
        many = self.queries("view_sales")
        self.assertLessEqual(many, few + 1)

    def test_summary_and_closing_pages_do_not_grow_with_sales(self):
        self.sell(2)
        few = self.queries("sales_summary")
        self.sell(12)
        self.assertLessEqual(self.queries("sales_summary"), few + 1)
