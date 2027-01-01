"""Stock take: snapshot, count, review, apply (safely), history, permissions."""
from django.test import Client, TestCase, override_settings
from django.urls import reverse

from accounts.models import AuditLog
from catalog.models import Category
from inventory.models import Inventory, InventoryStockHistory, StockTake, StockTakeLine

from .helpers import PASSWORD, make_product, make_tenant
from .test_rbac import add_staff


class Base(TestCase):
    def setUp(self):
        self.user, self.business = make_tenant("stk")
        self.soap = make_product(self.business, "Soap", stock=10, cost="2.00")
        self.rice = make_product(self.business, "Rice", stock=20, cost="5.00")
        self.client.login(username=self.user.username, password=PASSWORD)

    def start(self, **extra):
        self.client.post(reverse("stocktake_list"), extra)
        return StockTake.objects.filter(business=self.business).order_by("-id").first()

    def count(self, take, soap=None, rice=None, action="save"):
        data = {"action": action}
        for product, v in ((self.soap, soap), (self.rice, rice)):
            line = StockTakeLine.objects.get(stock_take=take, product=product)
            data[f"count_{line.pk}"] = "" if v is None else str(v)
        return self.client.post(reverse("stocktake_count", args=[take.pk]), data)

    def stock(self, p):
        return Inventory.objects.get(pk=p.pk).stock_quantity


class StartAndCountTests(Base):
    def test_start_snapshots_what_the_system_expects(self):
        make_product(self.business, "Service", stock=0).__class__.objects.filter(product_name="Service").update(track_stock=False)
        take = self.start()
        self.assertTrue(take.reference.startswith("ST-"))
        self.assertEqual({l.product.product_name: l.expected for l in take.lines.all()}, {"Soap": 10, "Rice": 20})   # untracked left out
        self.assertEqual(take.lines.get(product=self.rice).unit_cost, 5)

    def test_category_scope(self):
        cat = Category.objects.create(business=self.business, name="Food")
        Inventory.objects.filter(pk=self.rice.pk).update(category=cat)
        take = self.start(category=cat.pk)
        self.assertEqual([l.product.product_name for l in take.lines.all()], ["Rice"])

    def test_nothing_to_count_is_explained(self):
        Inventory.objects.update(track_stock=False)
        resp = self.client.post(reverse("stocktake_list"), {}, follow=True)
        self.assertContains(resp, "no stock-tracked products")
        self.assertFalse(StockTake.objects.exists())

    def test_blank_means_not_counted_and_progress_is_saved(self):
        take = self.start()
        self.count(take, soap=8)
        self.assertEqual(take.lines.get(product=self.soap).counted, 8)
        self.assertIsNone(take.lines.get(product=self.rice).counted)
        page = self.client.get(reverse("stocktake_count", args=[take.pk]))
        self.assertContains(page, 'value="8"')

    def test_a_bad_number_saves_nothing_and_keeps_what_was_typed(self):
        take = self.start()
        resp = self.client.post(reverse("stocktake_count", args=[take.pk]), {
            f"count_{take.lines.get(product=self.soap).pk}": "5", f"count_{take.lines.get(product=self.rice).pk}": "-3"})
        self.assertContains(resp, "whole numbers")
        self.assertContains(resp, 'value="-3"')
        self.assertIsNone(take.lines.get(product=self.soap).counted)

    def test_scanner_and_search_assets_are_on_the_page(self):
        take = self.start()
        html = self.client.get(reverse("stocktake_count", args=[take.pk])).content.decode()
        self.assertIn("js/stocktake.js", html)
        self.assertIn('data-search="soap', html)


class ApplyTests(Base):
    def apply(self, take):
        return self.client.post(reverse("stocktake_review", args=[take.pk]))

    def test_review_shows_differences_before_anything_changes(self):
        take = self.start()
        self.count(take, soap=7, rice=20, action="review")
        page = self.client.get(reverse("stocktake_review", args=[take.pk]))
        self.assertContains(page, "Soap")
        self.assertNotContains(page, "<strong>Rice</strong>")           # matched, so not listed
        self.assertEqual(page.context["units_short"], 3)
        self.assertEqual(float(page.context["value_short"]), 6.0)       # 3 x 2.00
        self.assertEqual(self.stock(self.soap), 10)                     # still untouched

    def test_applying_adjusts_stock_and_records_history_and_audit(self):
        take = self.start()
        self.count(take, soap=7, rice=25)
        self.apply(take)
        self.assertEqual((self.stock(self.soap), self.stock(self.rice)), (7, 25))
        h = InventoryStockHistory.objects.get(inventory=self.soap)
        self.assertEqual((h.previous_stock, h.quantity, h.new_stock, h.action_type, h.reference_number), (10, -3, 7, "adjustment", take.reference))
        self.assertIn("counted 7", h.note)
        entry = AuditLog.objects.get(action="Stock Take Completed")
        self.assertIn(take.reference, entry.description)
        take.refresh_from_db()
        self.assertEqual((take.status, take.completed_by), ("completed", self.user))

    def test_uncounted_products_are_left_alone(self):
        take = self.start()
        self.count(take, soap=4)
        self.apply(take)
        self.assertEqual((self.stock(self.soap), self.stock(self.rice)), (4, 20))
        self.assertFalse(InventoryStockHistory.objects.filter(inventory=self.rice).exists())

    def test_sales_made_during_the_count_are_kept(self):
        take = self.start()                                   # system expected 10
        Inventory.objects.filter(pk=self.soap.pk).update(stock_quantity=7)      # 3 sold while counting
        self.count(take, soap=8)                              # shelf shows 8 (should be 7 -> one extra unit found)
        self.apply(take)
        self.assertEqual(self.stock(self.soap), 5)            # 7 now + (8 - 10) = 5, not "set to 8"
        self.assertIn("so -2 applied", InventoryStockHistory.objects.get(inventory=self.soap).note)

    def test_stock_never_goes_below_zero(self):
        take = self.start()
        Inventory.objects.filter(pk=self.soap.pk).update(stock_quantity=1)
        self.count(take, soap=0)                              # delta -10 on top of 1
        self.apply(take)
        self.assertEqual(self.stock(self.soap), 0)

    def test_applying_twice_adjusts_once(self):
        take = self.start()
        self.count(take, soap=7)
        self.apply(take)
        resp = self.apply(take)
        self.assertRedirects(resp, reverse("stocktake_review", args=[take.pk]), fetch_redirect_response=False)
        self.assertEqual(self.stock(self.soap), 7)
        self.assertEqual(InventoryStockHistory.objects.filter(inventory=self.soap).count(), 1)

    def test_closed_count_cannot_be_edited(self):
        take = self.start()
        self.count(take, soap=7)
        self.apply(take)
        self.count(take, soap=1)
        self.assertEqual(take.lines.get(product=self.soap).counted, 7)
        self.assertRedirects(self.client.get(reverse("stocktake_count", args=[take.pk])), reverse("stocktake_review", args=[take.pk]),
                             fetch_redirect_response=False)

    def test_cancel_changes_nothing(self):
        take = self.start()
        self.count(take, soap=1)
        self.client.post(reverse("stocktake_cancel", args=[take.pk]))
        take.refresh_from_db()
        self.assertEqual(take.status, "cancelled")
        self.assertEqual(self.stock(self.soap), 10)
        self.assertTrue(AuditLog.objects.filter(action="Stock Take Cancelled").exists())

    def test_csv_is_formula_safe(self):
        Inventory.objects.filter(pk=self.soap.pk).update(product_name='=HYPERLINK("http://x")')
        take = self.start()
        body = self.client.get(reverse("stocktake_csv", args=[take.pk])).content.decode()
        self.assertIn("Expected", body)
        self.assertNotIn("\n=HYPERLINK", body)


@override_settings(RBAC_MODE="enforce")
class AccessTests(Base):
    def test_cashiers_cannot_use_stock_take(self):
        take = self.start()
        add_staff(self.business, "Cashier", "till5")
        till = Client()
        till.login(username="till5", password=PASSWORD)
        for name, args in (("stocktake_list", []), ("stocktake_count", [take.pk]), ("stocktake_review", [take.pk])):
            self.assertIn(till.get(reverse(name, args=args)).status_code, (302, 403), name)
        self.assertEqual(till.post(reverse("stocktake_review", args=[take.pk])).status_code in (302, 403), True)
        take.refresh_from_db()
        self.assertEqual(take.status, "counting")

    def test_another_business_cannot_see_it(self):
        take = self.start()
        other, _ = make_tenant("rival")
        rival = Client()
        rival.login(username=other.username, password=PASSWORD)
        for name in ("stocktake_count", "stocktake_review", "stocktake_csv"):
            self.assertEqual(rival.get(reverse(name, args=[take.pk])).status_code, 404, name)
        self.assertEqual(rival.post(reverse("stocktake_cancel", args=[take.pk])).status_code, 404)
