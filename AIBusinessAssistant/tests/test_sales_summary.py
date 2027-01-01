"""Sales summary & tax report: numbers, range rules, refunds, isolation, access, CSV."""
import datetime
from decimal import Decimal

from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from catalog.models import Category
from sales import reports
from sales.models import Sale, SaleItem, Tax

from .helpers import PASSWORD, make_product, make_tenant
from .test_rbac import add_staff


class Base(TestCase):
    def setUp(self):
        self.user, self.business = make_tenant("rep")
        cat = Category.objects.create(business=self.business, name="Toiletries")
        self.soap = make_product(self.business, "Soap", stock=100, cost="2.00", price="10.00")
        self.soap.category = cat
        self.soap.save()
        self.rice = make_product(self.business, "Rice", stock=100, cost="5.00", price="8.00")
        self.vat = Tax.objects.create(business=self.business, name="VAT", tax_percentage=10, active=True)
        self.business.auto_apply_charges = False      # these tests pick the tax by hand, sale by sale
        self.business.save()
        self.client.login(username=self.user.username, password=PASSWORD)

    def sell(self, product, qty, method="Cash", tax=None, sale_type="Completed"):
        data = {"payment_method": method, "amount_paid": "1000", "sale_type": sale_type,
                "product_id": [str(product.pk)], "quantity": [str(qty)]}
        if tax:
            data["tax"] = tax.pk
        self.client.post(reverse("sales"), data)
        return Sale.objects.filter(business=self.business).latest("id")

    def data(self):
        today = timezone.localdate()
        return reports.build(self.business, today, today)


class NumbersTests(Base):
    def test_tax_method_category_and_profit(self):
        self.sell(self.soap, 3, "Cash", self.vat)            # 30 + 3 tax
        self.sell(self.rice, 2, "Card")                       # 16, no tax
        d = self.data()
        t = d["totals"]
        self.assertEqual((t["sales"], t["subtotal"], t["tax"], t["total"]), (2, Decimal("46.00"), Decimal("3.00"), Decimal("49.00")))
        self.assertEqual(t["profit"], Decimal("24.00") + Decimal("6.00"))
        tax = {r["name"]: r for r in d["by_tax"]}
        self.assertEqual(tax["VAT"]["tax"], Decimal("3.00"))
        self.assertEqual(tax["VAT"]["base"], Decimal("30.00"))
        self.assertEqual(tax["No tax"]["sales"], 1)
        self.assertEqual({r["name"]: r["total"] for r in d["by_method"]}, {"Cash": Decimal("33.00"), "Card": Decimal("16.00")})
        cat = {r["name"]: r for r in d["by_category"]}
        self.assertEqual(cat["Toiletries"]["revenue"], Decimal("30.00"))
        self.assertEqual(cat["Uncategorised"]["units"], 2)

    def test_proforma_not_counted_and_refunds_reduce_everything(self):
        self.sell(self.rice, 1, sale_type="Proforma")
        sale = self.sell(self.soap, 3, "Cash", self.vat)
        item = SaleItem.objects.get(sale=sale)
        self.client.post(reverse("refund_sale", args=[sale.pk]), {"items": [item.pk], f"qty_{item.pk}": "1", "reason": "x"})
        d = self.data()
        self.assertEqual(d["totals"]["sales"], 1)
        self.assertEqual(d["totals"]["tax"], Decimal("2.00"))
        self.assertEqual(d["totals"]["profit"], Decimal("16.00"))
        self.assertEqual(d["by_category"][0]["units"], 2)

    def test_range_is_by_local_day_and_other_business_excluded(self):
        sale = self.sell(self.rice, 1)
        Sale.objects.filter(pk=sale.pk).update(created_at=timezone.now() - datetime.timedelta(days=3))
        other_user, other = make_tenant("elsewhere")
        Sale.objects.create(business=other, payment_method="Cash", subtotal=999, total=999, status="Completed")
        self.assertEqual(self.data()["totals"]["sales"], 0)
        today = timezone.localdate()
        wide = reports.build(self.business, today - datetime.timedelta(days=5), today)
        self.assertEqual((wide["totals"]["sales"], wide["totals"]["total"]), (1, Decimal("8.00")))


class RangeTests(TestCase):
    def test_parsing_defaults_swaps_and_caps(self):
        today = datetime.date(2026, 12, 26)
        self.assertEqual(reports.parse_range("", "garbage", today), (datetime.date(2026, 12, 1), today))
        self.assertEqual(reports.parse_range("2026-12-20", "2026-12-10", today), (datetime.date(2026, 12, 10), datetime.date(2026, 12, 20)))
        first, last = reports.parse_range("2000-01-01", "2026-12-26", today)
        self.assertEqual((last - first).days, reports.MAX_DAYS - 1)


class PageTests(Base):
    def test_page_csv_and_bad_input(self):
        self.sell(self.soap, 1, "Cash", self.vat)
        self.assertContains(self.client.get(reverse("sales_summary")), "VAT")
        self.assertEqual(self.client.get(reverse("sales_summary"), {"from": "x", "to": "y"}).status_code, 200)
        body = self.client.get(reverse("sales_summary_csv")).content.decode()
        self.assertIn("VAT,1,10.00,1.00", body)
        self.assertIn("Toiletries,1,10.00,8.00", body)

    def test_csv_text_is_formula_safe(self):
        Tax.objects.create(business=self.business, name="=cmd|' /C calc'!A0", tax_percentage=5, active=True)
        t = Tax.objects.get(name__startswith="=cmd")
        self.sell(self.rice, 1, tax=t)
        body = self.client.get(reverse("sales_summary_csv")).content.decode()
        self.assertNotIn("\n=cmd", body)

    def test_management_only(self):
        add_staff(self.business, "Cashier", "rep1")
        c = self.__class__.client_class()
        c.login(username="rep1", password=PASSWORD)
        from django.test import override_settings
        with override_settings(RBAC_MODE="enforce"):
            self.assertEqual(c.get(reverse("sales_summary")).status_code, 302)
            self.assertEqual(c.get(reverse("sales_summary_csv")).status_code, 302)
