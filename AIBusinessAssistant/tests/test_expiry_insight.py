"""Expiry tracking and the per-product insight page: numbers, tenant isolation, stock effects."""
import csv
import datetime
import io
from decimal import Decimal

from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from accounts.models import AuditLog
from inventory.models import InventoryStockHistory, ProductBatch
from sales.models import Sale, SaleItem

from .helpers import PASSWORD, make_product, make_tenant


def batch(business, product, days, qty=10, cost="2.00", number=None):
    return ProductBatch.objects.create(
        business=business, product=product, quantity=qty, initial_quantity=qty, cost_price=Decimal(cost),
        expiry_date=timezone.now().date() + datetime.timedelta(days=days),
        batch_number=number or f"B{days}")


class ExpiryTests(TestCase):
    def setUp(self):
        self.owner, self.biz = make_tenant("exa")
        self.other_owner, self.other = make_tenant("exb")
        self.product = make_product(self.biz, "Syrup", stock=30)
        self.client.login(username=self.owner.username, password=PASSWORD)

    def test_status_bands(self):
        self.assertEqual(batch(self.biz, self.product, -1).expiry_status, "expired")
        self.assertEqual(batch(self.biz, self.product, 3).expiry_status, "critical")
        self.assertEqual(batch(self.biz, self.product, 20).expiry_status, "warning")
        self.assertEqual(batch(self.biz, self.product, 90).expiry_status, "healthy")

    def test_dashboard_counts_value_at_risk_and_tenant_isolation(self):
        batch(self.biz, self.product, -2, qty=5, cost="4.00")      # expired, 20.00 at risk
        batch(self.biz, self.product, 3, qty=2, cost="10.00")      # critical, 20.00
        batch(self.biz, self.product, 20, qty=1, cost="5.00")      # warning, 5.00
        batch(self.biz, self.product, 200, qty=100, cost="9.00")   # healthy: not at risk
        batch(self.other, make_product(self.other, "Foreign"), -1, qty=999, cost="99.00", number="FOREIGN")
        r = self.client.get(reverse("expiry_dashboard"))
        ctx = r.context
        self.assertEqual((ctx["expired_count"], ctx["critical_count"], ctx["warning_count"], ctx["healthy_count"], ctx["total_batches"]), (1, 1, 1, 1, 4))
        self.assertEqual(ctx["value_at_risk"], Decimal("45.00"))
        self.assertNotContains(r, "FOREIGN")

    def test_tabs_and_search_filter_the_list_but_not_the_counters(self):
        batch(self.biz, self.product, -2, number="OLD1")
        batch(self.biz, self.product, 90, number="FRESH1")
        r = self.client.get(reverse("expiry_dashboard"), {"tab": "expired"})
        self.assertContains(r, "OLD1")
        self.assertNotContains(r, "FRESH1")
        self.assertEqual(r.context["total_batches"], 2)
        r = self.client.get(reverse("expiry_dashboard"), {"search": "FRESH"})
        self.assertContains(r, "FRESH1")
        self.assertNotContains(r, "OLD1")

    def test_csv_export_matches_the_filter_and_is_scoped(self):
        batch(self.biz, self.product, -2, number="OLD1")
        batch(self.biz, self.product, 90, number="FRESH1")
        batch(self.other, make_product(self.other, "Foreign"), -1, number="FOREIGN")
        rows = list(csv.reader(io.StringIO(self.client.get(reverse("export_expiry_csv"), {"tab": "expired"}).content.decode())))
        self.assertEqual(rows[0][0], "Product")
        self.assertEqual([r[1] for r in rows[1:]], ["OLD1"])

    def test_adding_a_batch_can_also_add_to_stock_and_is_audited(self):
        before = self.product.stock_quantity
        r = self.client.post(reverse("add_batch"), {
            "product": self.product.pk, "batch_number": "NEW1", "quantity": 7, "cost_price": "3.00",
            "expiry_date": (timezone.now().date() + datetime.timedelta(days=60)).isoformat(),
            "received_date": timezone.now().date().isoformat(), "also_add_to_stock": "on"})
        self.assertEqual(r.status_code, 302)
        self.product.refresh_from_db()
        self.assertEqual(self.product.stock_quantity, before + 7)
        self.assertTrue(InventoryStockHistory.objects.filter(inventory=self.product, action_type="restock", quantity=7).exists())
        self.assertTrue(AuditLog.objects.filter(action="Batch Added", user=self.owner).exists())

    def test_adding_a_batch_without_the_checkbox_leaves_stock_alone(self):
        before = self.product.stock_quantity
        self.client.post(reverse("add_batch"), {
            "product": self.product.pk, "batch_number": "NEW2", "quantity": 7, "cost_price": "3.00",
            "expiry_date": (timezone.now().date() + datetime.timedelta(days=60)).isoformat(),
            "received_date": timezone.now().date().isoformat()})
        self.product.refresh_from_db()
        self.assertEqual(self.product.stock_quantity, before)
        self.assertTrue(ProductBatch.objects.filter(business=self.biz, batch_number="NEW2").exists())

    def test_disposal_reduces_stock_keeps_a_record_and_closes_an_empty_batch(self):
        b = batch(self.biz, self.product, -1, qty=10)
        self.client.post(reverse("dispose_batch", args=[b.pk]), {"quantity": 4, "reason": "Spoiled"})
        b.refresh_from_db()
        self.product.refresh_from_db()
        self.assertEqual((b.quantity, b.disposed_quantity, b.status), (6, 4, "active"))
        self.assertEqual(self.product.stock_quantity, 26)
        hist = InventoryStockHistory.objects.get(inventory=self.product, action_type="expired")
        self.assertEqual((hist.quantity, hist.previous_stock, hist.new_stock), (-4, 30, 26))
        self.assertTrue(AuditLog.objects.filter(action="Batch Disposed").exists())
        self.client.post(reverse("dispose_batch", args=[b.pk]), {"quantity": 6})
        b.refresh_from_db()
        self.assertEqual((b.quantity, b.status), (0, "disposed"))

    def test_cannot_dispose_more_than_the_batch_holds(self):
        b = batch(self.biz, self.product, -1, qty=3)
        self.client.post(reverse("dispose_batch", args=[b.pk]), {"quantity": 50})
        b.refresh_from_db()
        self.product.refresh_from_db()
        self.assertEqual((b.quantity, self.product.stock_quantity), (3, 30))

    def test_stock_never_goes_negative_when_the_batch_record_has_drifted(self):
        product = make_product(self.biz, "Drifted", stock=2)
        b = batch(self.biz, product, -1, qty=10)                 # batch says 10, shelf has 2
        self.client.post(reverse("dispose_batch", args=[b.pk]), {"quantity": 10})
        product.refresh_from_db()
        self.assertEqual(product.stock_quantity, 0)

    def test_other_business_cannot_dispose_my_batch_and_get_is_not_allowed(self):
        b = batch(self.biz, self.product, -1, qty=5)
        self.client.logout()
        self.client.login(username=self.other_owner.username, password=PASSWORD)
        self.assertEqual(self.client.post(reverse("dispose_batch", args=[b.pk]), {"quantity": 1}).status_code, 404)
        self.client.logout()
        self.client.login(username=self.owner.username, password=PASSWORD)
        self.assertEqual(self.client.get(reverse("dispose_batch", args=[b.pk])).status_code, 405)
        b.refresh_from_db()
        self.assertEqual(b.quantity, 5)


class ProductInsightTests(TestCase):
    def setUp(self):
        self.owner, self.biz = make_tenant("ina")
        self.other_owner, self.other = make_tenant("inb")
        self.client.login(username=self.owner.username, password=PASSWORD)

    def get(self, product):
        return self.client.get(reverse("product_intelligence", args=[product.pk]))

    def sell(self, product, qty, days_ago=1, refunded=0):
        sale = Sale.objects.create(business=self.biz, status="Completed", total=Decimal("1"))
        Sale.objects.filter(pk=sale.pk).update(created_at=timezone.now() - datetime.timedelta(days=days_ago))
        return SaleItem.objects.create(sale=sale, product=product, quantity=qty, price=Decimal("5.00"), refunded_quantity=refunded)

    def test_another_business_gets_a_404(self):
        theirs = make_product(self.other, "Theirs")
        self.assertEqual(self.get(theirs).status_code, 404)

    def test_new_product_has_no_forecast_and_no_alarm(self):
        p = make_product(self.biz, "Quiet", stock=50)
        ctx = self.get(p).context
        self.assertEqual(ctx["forecast_status"], "insufficient_data")
        self.assertIsNone(ctx["days_of_stock_left"])
        self.assertEqual(ctx["alerts"][0]["type"], "success")

    def test_sales_velocity_drives_the_forecast(self):
        p = make_product(self.biz, "Fast", stock=20)
        self.sell(p, 30)                                       # 30 units in 30 days = 1/day -> 20 days left
        ctx = self.get(p).context
        self.assertEqual(ctx["units_sold_30d"], 30)
        self.assertEqual(ctx["days_of_stock_left"], 20.0)
        self.assertEqual(ctx["forecast_status"], "watch")
        fast = make_product(self.biz, "Faster", stock=5)
        self.sell(fast, 30)
        self.assertEqual(self.get(fast).context["forecast_status"], "critical")

    def test_refunded_units_do_not_count_as_sold_and_old_sales_fall_out_of_the_30_day_window(self):
        p = make_product(self.biz, "Refunded", stock=100)
        self.sell(p, 10, refunded=4)
        self.sell(p, 8, days_ago=60)
        ctx = self.get(p).context
        self.assertEqual(ctx["units_sold_30d"], 6)
        self.assertEqual(ctx["units_sold_90d"], 14)

    def test_other_business_sales_are_not_counted(self):
        p = make_product(self.biz, "Mine", stock=10)
        sale = Sale.objects.create(business=self.other, status="Completed", total=Decimal("1"))
        SaleItem.objects.create(sale=sale, product=p, quantity=50, price=Decimal("1.00"))
        self.assertEqual(self.get(p).context["units_sold_30d"], 0)

    def test_stock_and_expiry_alerts(self):
        p = make_product(self.biz, "Risky", stock=0)
        batch(self.biz, p, -3, qty=2, cost="10.00")
        batch(self.biz, p, 2, qty=1, cost="5.00")
        ctx = self.get(p).context
        messages = " ".join(a["message"] for a in ctx["alerts"])
        self.assertIn("out of stock", messages)
        self.assertIn("already expired", messages)
        self.assertIn("within 7 days", messages)
        self.assertEqual(ctx["expiry_value_at_risk"], Decimal("25.00"))
