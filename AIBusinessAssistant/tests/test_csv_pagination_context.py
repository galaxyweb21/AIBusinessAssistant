import csv
import datetime
import io
from decimal import Decimal

from django.template import Context, Template
from django.test import RequestFactory, TestCase
from django.urls import reverse
from django.utils import timezone

from accounts.csv_utils import safe_cell, safe_row
from dashboard.services.context_builders.sales_context import build_sales_context
from inventory.models import InventoryStockHistory, ProductBatch
from sales.models import Sale, SaleItem

from .helpers import PASSWORD, make_product, make_tenant

EVIL = "=HYPERLINK(\"http://evil.example\",\"x\")"


class SafeCellTests(TestCase):
    def test_text_that_could_run_as_a_formula_is_neutralised(self):
        for text in ("=1+1", "+cmd", "@SUM(A1)", "-1+1", "\t=x", "-cmd"):
            self.assertTrue(safe_cell(text).startswith("'"), text)

    def test_numbers_placeholders_and_normal_text_are_untouched(self):
        for value in (5, -4, 3.5, Decimal("-2.50"), "-", "-12", "-1,250.50", "Soap", "", None):
            self.assertEqual(safe_cell(value), value)
        self.assertEqual(safe_row(["a", 1, "=x"]), ["a", 1, "'=x"])


class ExportsAreFormulaSafeTests(TestCase):
    def setUp(self):
        self.owner, self.biz = make_tenant("csv")
        self.client.login(username=self.owner.username, password=PASSWORD)
        self.product = make_product(self.biz, EVIL, stock=10)

    def cells(self, response):
        return [c for row in csv.reader(io.StringIO(response.content.decode())) for c in row]

    def test_expiry_export(self):
        ProductBatch.objects.create(business=self.biz, product=self.product, quantity=1, initial_quantity=1,
                                    expiry_date=timezone.now().date() + datetime.timedelta(days=5), batch_number="=B1")
        cells = self.cells(self.client.get(reverse("export_expiry_csv")))
        self.assertIn("'" + EVIL, cells)
        self.assertIn("'=B1", cells)
        self.assertFalse([c for c in cells if c.startswith("=")])

    def test_stock_history_export_keeps_negative_quantities_as_numbers(self):
        InventoryStockHistory.objects.create(business=self.biz, inventory=self.product, previous_stock=10, quantity=-4,
                                             new_stock=6, action_type="damaged", remarks="=cmd")
        cells = self.cells(self.client.get(reverse("export_inventory_history_csv")))
        self.assertIn("'" + EVIL, cells)
        self.assertIn("-4", cells)                         # a real number, not prefixed
        self.assertIn("'=cmd", cells)


class PaginationTagTests(TestCase):
    def render(self, tpl, **ctx):
        return Template("{% load pagination_tags %}" + tpl).render(Context(ctx)).strip()

    def test_query_keeps_filters_and_replaces_only_the_page(self):
        request = RequestFactory().get("/x/?q=soap&page=2&tab=expired")
        out = self.render("{% pagination_query request 5 %}", request=request)
        import html
        self.assertEqual(sorted(html.unescape(out).split("&")), ["page=5", "q=soap", "tab=expired"])   # escaped for use inside href=""
        self.assertEqual(self.render("{% pagination_query None 3 %}", request=None), "page=3")

    def test_window_shows_first_last_and_ellipses(self):
        from django.core.paginator import Paginator
        pages = Paginator(list(range(200)), 10)

        def window(n):
            from inventory.templatetags.pagination_tags import pagination_window
            return pagination_window(pages.page(n))
        self.assertEqual(window(1), [1, 2, 3, None, 20])
        self.assertEqual(window(10), [1, None, 8, 9, 10, 11, 12, None, 20])
        self.assertEqual(window(20), [1, None, 18, 19, 20])
        from inventory.templatetags.pagination_tags import pagination_window
        self.assertEqual(pagination_window(None), [])
        self.assertEqual(pagination_window(Paginator([1], 10).page(1)), [1])


class SalesContextTests(TestCase):
    def setUp(self):
        _, self.biz = make_tenant("ctxa")
        _, self.other = make_tenant("ctxb")

    def sale(self, business, total, days_ago=0, product=None, qty=1):
        s = Sale.objects.create(business=business, status="Completed", total=Decimal(total))
        if days_ago:
            Sale.objects.filter(pk=s.pk).update(created_at=timezone.now() - datetime.timedelta(days=days_ago))
        if product:
            SaleItem.objects.create(sale=s, product=product, quantity=qty, price=Decimal(total))
        return s

    def test_empty_business(self):
        text = build_sales_context(self.biz)
        self.assertIn("TOTAL SALES COUNT:\n0", text)
        self.assertIn("No sales found", text)
        self.assertIn("SALES TREND:\nSTABLE", text)
        self.assertIn("TOP SELLING PRODUCT:\nNone", text)

    def test_totals_trend_top_product_and_isolation(self):
        soap = make_product(self.biz, "Soap")
        self.sale(self.biz, "100.00", product=soap, qty=3)
        self.sale(self.biz, "40.00", days_ago=10)            # last week window
        self.sale(self.other, "9999.00", product=make_product(self.other, "Foreign"), qty=50)
        text = build_sales_context(self.biz)
        self.assertRegex(text, r"TOTAL REVENUE:\nGHS 140(\.00)?\n")
        self.assertIn("TOTAL SALES COUNT:\n2", text)
        self.assertIn("SALES TREND:\nUP", text)
        self.assertIn("TOP SELLING PRODUCT:\nSoap", text)
        self.assertIn("HIGHEST SALE ALL TIME:\nGHS 100.00", text)
        self.assertNotIn("9999", text)
        self.assertNotIn("Foreign", text)

    def test_down_trend(self):
        self.sale(self.biz, "10.00")
        self.sale(self.biz, "80.00", days_ago=10)
        self.assertIn("SALES TREND:\nDOWN", build_sales_context(self.biz))

    def test_only_completed_sales_count_as_revenue(self):
        soap = make_product(self.biz, "Soap")
        self.sale(self.biz, "100.00", product=soap, qty=2)
        for status in ("Pending", "Refunded", "Proforma"):
            s = Sale.objects.create(business=self.biz, status=status, total=Decimal("500.00"))
            SaleItem.objects.create(sale=s, product=make_product(self.biz, f"Other {status}"), quantity=40, price=Decimal("500.00"))
        text = build_sales_context(self.biz)
        self.assertRegex(text, r"TOTAL REVENUE:\nGHS 100(\.00)?\n")
        self.assertIn("TOTAL SALES COUNT:\n1", text)
        self.assertIn("TOP SELLING PRODUCT:\nSoap", text)          # the 40-unit non-completed lines are ignored
        self.assertNotIn("GHS 500", text)                           # ("500" alone can appear inside a timestamp)
        self.assertNotIn("500.00", text)
