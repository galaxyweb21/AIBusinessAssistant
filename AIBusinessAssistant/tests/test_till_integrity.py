"""Sale and refund integrity: a replayed sale, half-done refunds and refunds of pro-forma invoices."""
from decimal import Decimal

from django.test import TestCase
from django.urls import reverse

from inventory.models import Inventory
from sales.models import Refund, Sale, SaleItem

from .helpers import PASSWORD, make_product, make_tenant


class TillBase(TestCase):
    def setUp(self):
        self.user, self.business = make_tenant("till")
        self.soap = make_product(self.business, "Soap", stock=10, price="10.00")
        self.rice = make_product(self.business, "Rice", stock=10, price="20.00")
        self.client.login(username=self.user.username, password=PASSWORD)

    def stock(self, product):
        return Inventory.objects.get(pk=product.pk).stock_quantity

    def sell(self, sale_type="Completed", token=None, items=None):
        items = items or [(self.soap, 2), (self.rice, 1)]
        data = {"payment_method": "Cash", "amount_paid": "100.00", "sale_type": sale_type,
                "product_id": [str(p.pk) for p, _ in items], "quantity": [str(q) for _, q in items]}
        if token is not None:
            data["pos_token"] = token
        return self.client.post(reverse("sales"), data)


class ReplayedSaleTests(TillBase):
    def test_same_token_twice_makes_one_sale_and_takes_stock_once(self):
        self.sell(token="abc123")
        again = self.sell(token="abc123")
        self.assertEqual(Sale.objects.filter(business=self.business).count(), 1)
        self.assertEqual(self.stock(self.soap), 8)
        self.assertRedirects(again, reverse("sales"), fetch_redirect_response=False)

    def test_different_tokens_are_separate_sales(self):
        self.sell(token="one")
        self.sell(token="two")
        self.assertEqual(Sale.objects.filter(business=self.business).count(), 2)
        self.assertEqual(self.stock(self.soap), 6)

    def test_sales_without_a_token_still_work(self):
        self.sell()
        self.sell()
        self.assertEqual(Sale.objects.filter(business=self.business).count(), 2)

    def test_pos_page_carries_a_fresh_token_each_time(self):
        a = self.client.get(reverse("sales")).content.decode()
        b = self.client.get(reverse("sales")).content.decode()
        import re
        ta = re.search(r'name="pos_token" value="(\w{32})"', a)
        tb = re.search(r'name="pos_token" value="(\w{32})"', b)
        self.assertTrue(ta and tb)
        self.assertNotEqual(ta.group(1), tb.group(1))

    def test_a_failed_sale_does_not_use_up_its_token(self):
        self.sell(token="retry", items=[(self.soap, 999)])        # not enough stock
        self.assertFalse(Sale.objects.filter(business=self.business).exists())
        self.sell(token="retry", items=[(self.soap, 1)])           # the corrected retry goes through
        self.assertEqual(Sale.objects.filter(business=self.business).count(), 1)


class RefundIntegrityTests(TillBase):
    def setUp(self):
        super().setUp()
        self.sell()
        self.sale = Sale.objects.get(business=self.business)
        self.soap_line = SaleItem.objects.get(sale=self.sale, product=self.soap)
        self.rice_line = SaleItem.objects.get(sale=self.sale, product=self.rice)
        self.url = reverse("refund_sale", args=[self.sale.pk])

    def test_a_good_refund_restores_stock(self):
        self.client.post(self.url, {"items": [self.soap_line.pk], f"qty_{self.soap_line.pk}": "1", "reason": "faulty"})
        self.assertEqual(self.stock(self.soap), 9)
        self.assertEqual(Refund.objects.filter(sale=self.sale).count(), 1)

    def test_a_bad_line_leaves_nothing_half_refunded(self):
        self.client.post(self.url, {
            "items": [self.soap_line.pk, self.rice_line.pk],
            f"qty_{self.soap_line.pk}": "1",
            f"qty_{self.rice_line.pk}": "5",          # only 1 was sold
            "reason": "mistake"})
        self.assertEqual(self.stock(self.soap), 8, "the valid first line must not have been refunded")
        self.assertEqual(Refund.objects.filter(sale=self.sale).count(), 0)
        self.soap_line.refresh_from_db()
        self.assertEqual(self.soap_line.refunded_quantity, 0)
        self.assertEqual(Sale.objects.get(pk=self.sale.pk).status, "Completed")

    def test_cannot_refund_more_than_was_sold_in_two_goes(self):
        self.client.post(self.url, {"items": [self.rice_line.pk], f"qty_{self.rice_line.pk}": "1"})
        self.client.post(self.url, {"items": [self.rice_line.pk], f"qty_{self.rice_line.pk}": "1"})
        self.assertEqual(self.stock(self.rice), 10)       # 9 after the sale, +1 once

    def test_a_proforma_invoice_cannot_be_refunded(self):
        self.sell("Proforma", items=[(self.soap, 3)])
        pro = Sale.objects.get(business=self.business, status="Proforma")
        line = SaleItem.objects.get(sale=pro)
        before = self.stock(self.soap)
        self.client.post(reverse("refund_sale", args=[pro.pk]), {"items": [line.pk], f"qty_{line.pk}": "3"})
        self.assertEqual(self.stock(self.soap), before, "stock that was never taken must not be added")
        self.assertFalse(Refund.objects.filter(sale=pro).exists())
        self.assertFalse(pro.can_refund)


class UnknownProductLineTests(TillBase):
    def test_a_line_for_a_product_that_is_gone_stops_the_whole_sale(self):
        gone = make_product(self.business, "Gone", stock=5, price="4.00")
        gone_id = gone.pk
        gone.delete()
        resp = self.client.post(reverse("sales"), {"payment_method": "Cash", "amount_paid": "100", "sale_type": "Completed",
                                                   "product_id": [str(self.soap.pk), str(gone_id)], "quantity": ["1", "1"]}, follow=True)
        self.assertContains(resp, "no longer available")
        self.assertFalse(Sale.objects.filter(business=self.business).exists())
        self.assertEqual(self.stock(self.soap), 10)

    def test_a_product_from_another_business_is_refused_too(self):
        other_user, other = make_tenant("elsewhere")
        theirs = make_product(other, "Theirs", stock=5)
        self.client.post(reverse("sales"), {"payment_method": "Cash", "amount_paid": "100", "sale_type": "Completed",
                                            "product_id": [str(self.soap.pk), str(theirs.pk)], "quantity": ["1", "1"]})
        self.assertFalse(Sale.objects.filter(business=self.business).exists())
        self.assertEqual(Inventory.objects.get(pk=theirs.pk).stock_quantity, 5)


class OwedAmountTests(TillBase):
    def sell_short(self):
        return self.client.post(reverse("sales"), {"payment_method": "Cash", "amount_paid": "5.00", "sale_type": "Completed",
                                                   "product_id": [str(self.soap.pk)], "quantity": ["2"]}, follow=True)      # total 20

    def test_default_keeps_the_sale_but_says_what_is_owed_everywhere(self):
        resp = self.sell_short()
        self.assertContains(resp, "15.00 is still owed")
        self.assertEqual(Sale.objects.get(business=self.business).status, "Completed")
        from accounts.models import AuditLog
        self.assertIn("OWED 15.00", AuditLog.objects.get(action="Sale Completed").description)

    def test_strict_mode_refuses_an_underpaid_sale(self):
        from django.test import override_settings
        with override_settings(POS_REQUIRE_FULL_PAYMENT=True):
            resp = self.sell_short()
            self.assertContains(resp, "less than the total")
            self.assertFalse(Sale.objects.filter(business=self.business).exists())
            self.assertEqual(self.stock(self.soap), 10)
            ok = self.client.post(reverse("sales"), {"payment_method": "Cash", "amount_paid": "20.00", "sale_type": "Completed",
                                                     "product_id": [str(self.soap.pk)], "quantity": ["2"]})
            self.assertEqual(Sale.objects.filter(business=self.business).count(), 1)

    def test_proforma_is_never_blocked_by_payment(self):
        from django.test import override_settings
        with override_settings(POS_REQUIRE_FULL_PAYMENT=True):
            self.sell("Proforma")
        self.assertTrue(Sale.objects.filter(business=self.business, status="Proforma").exists())


class EditingASaleKeepsTotalsRight(TillBase):
    def setUp(self):
        super().setUp()
        from sales.models import Discount, Tax
        self.vat = Tax.objects.create(business=self.business, name="VAT", tax_percentage=10, active=True)
        self.vat2 = Tax.objects.create(business=self.business, name="VAT15", tax_percentage=15, active=True)
        self.business.auto_apply_charges = False      # these tests pick the tax by hand
        self.business.save()
        self.sell(items=[(self.soap, 3)])                       # subtotal 30
        self.sale = Sale.objects.get(business=self.business)

    def edit(self, **fields):
        data = {"customer": "", "payment_method": "Cash", "tax": "", "discount": ""}
        data.update(fields)
        return self.client.post(reverse("update_sales", args=[self.sale.pk]), data)

    def totals(self):
        s = Sale.objects.get(pk=self.sale.pk)
        return (s.subtotal, s.tax_amount, s.total, s.change)

    def test_adding_a_tax_updates_the_total_and_change(self):
        self.edit(tax=self.vat.pk)
        self.assertEqual(self.totals(), (30, 3, 33, 67))        # paid 100
        self.edit(tax=self.vat2.pk)
        self.assertEqual(self.totals()[2], Decimal("34.50"))
        self.edit(tax="")
        self.assertEqual(self.totals()[2], 30)

    def test_unchanged_tax_keeps_its_original_rate_even_if_the_rate_was_edited_later(self):
        self.edit(tax=self.vat.pk)
        self.vat.tax_percentage = 50
        self.vat.save()
        self.edit(tax=self.vat.pk, payment_method="Card")        # only the payment method changes
        self.assertEqual(self.totals()[2], 33)

    def test_after_a_partial_refund_the_edit_uses_what_is_left(self):
        line = SaleItem.objects.get(sale=self.sale)
        self.client.post(reverse("refund_sale", args=[self.sale.pk]), {"items": [line.pk], f"qty_{line.pk}": "1", "reason": "x"})
        self.edit(tax=self.vat.pk)
        self.assertEqual(self.totals()[:3], (20, 2, 22))          # 2 units left

    def test_the_log_shows_before_and_after(self):
        from accounts.models import AuditLog
        self.edit(tax=self.vat.pk, payment_method="Card")
        desc = AuditLog.objects.filter(action="Sale Updated").latest("id").description
        self.assertIn("Total 30.00 -> 33.00", desc)
        self.assertIn("tax none -> VAT", desc)
        self.assertIn("payment Cash -> Card", desc)
