"""Every active tax and running discount is added to a sale automatically, listed line by line on the receipt."""
from datetime import timedelta
from decimal import Decimal

from django.urls import reverse
from django.utils import timezone

from sales.models import Discount, Sale, SaleCharge, Tax

from .test_till_integrity import TillBase


class AutoChargeTests(TillBase):
    def setUp(self):
        super().setUp()
        Tax.objects.create(business=self.business, name="VAT", tax_percentage=Decimal("15.00"), active=True)
        Tax.objects.create(business=self.business, name="Levy", tax_percentage=Decimal("2.50"), active=True)
        Tax.objects.create(business=self.business, name="Old tax", tax_percentage=Decimal("9.00"), active=False)
        Discount.objects.create(business=self.business, name="Loyalty", percentage=Decimal("10.00"), active=True)
        Discount.objects.create(business=self.business, name="Expired", percentage=Decimal("50.00"), active=True,
                                end_date=timezone.localdate() - timedelta(days=3))

    def last(self):
        return Sale.objects.filter(business=self.business).latest("id")

    def test_everything_active_is_applied_with_no_selection(self):
        self.sell()                                   # 2 x 10 + 1 x 20 = 40.00
        sale = self.last()
        self.assertEqual(sale.subtotal, Decimal("40.00"))
        self.assertEqual(sale.tax_amount, Decimal("7.00"))        # 15% = 6.00 and 2.5% = 1.00
        self.assertEqual(sale.discount_amount, Decimal("4.00"))   # the expired 50% is ignored
        self.assertEqual(sale.total, Decimal("43.00"))
        lines = list(SaleCharge.objects.filter(sale=sale).values_list("kind", "name", "amount"))
        self.assertEqual(sorted(lines), [("discount", "Loyalty", Decimal("4.00")), ("tax", "Levy", Decimal("1.00")),
                                         ("tax", "VAT", Decimal("6.00"))])
        self.assertIsNone(sale.tax)                                # two taxes: no single one to point at

    def test_receipt_lists_each_line(self):
        self.sell()
        html = self.client.get(reverse("pos_receipt", args=[self.last().pk])).content.decode()
        for text in ("VAT (15%)", "Levy (2.50%)", "Loyalty (10%)"):
            self.assertIn(text, html)

    def test_checkout_chips_choose_exactly_what_was_ticked(self):
        vat = Tax.objects.get(name="VAT")
        data = {"payment_method": "Cash", "amount_paid": "100", "sale_type": "Completed", "charges_mode": "chips",
                "tax_ids": [str(vat.pk), "999999"], "product_id": [str(self.soap.pk)], "quantity": ["1"]}
        self.client.post(reverse("sales"), data)
        sale = self.last()
        self.assertEqual((sale.tax_amount, sale.discount_amount, sale.total), (Decimal("1.50"), Decimal("0.00"), Decimal("11.50")))
        self.assertEqual(sale.tax, vat)                            # exactly one tax: kept on the sale as before

    def test_nothing_ticked_means_no_tax_or_discount(self):
        self.client.post(reverse("sales"), {"payment_method": "Cash", "amount_paid": "100", "sale_type": "Completed",
                                            "charges_mode": "chips", "product_id": [str(self.soap.pk)], "quantity": ["1"]})
        self.assertEqual(self.last().total, Decimal("10.00"))

    def test_named_single_tax_still_wins(self):
        levy = Tax.objects.get(name="Levy")
        self.client.post(reverse("sales"), {"payment_method": "Cash", "amount_paid": "100", "sale_type": "Completed",
                                            "tax": str(levy.pk), "product_id": [str(self.soap.pk)], "quantity": ["2"]})
        sale = self.last()
        self.assertEqual((sale.tax_amount, sale.discount_amount), (Decimal("0.50"), Decimal("0.00")))

    def test_switched_off_means_manual(self):
        self.business.auto_apply_charges = False
        self.business.save()
        self.sell()
        sale = self.last()
        self.assertEqual((sale.tax_amount, sale.discount_amount, sale.total), (0, 0, Decimal("40.00")))

    def test_discounts_never_push_the_total_below_zero(self):
        Discount.objects.create(business=self.business, name="Huge", percentage=Decimal("100.00"), active=True)
        self.sell()
        sale = self.last()
        self.assertEqual(sale.discount_amount, Decimal("40.00"))
        self.assertGreaterEqual(sale.total, 0)

    def test_pro_forma_gets_them_too(self):
        self.sell("Proforma")
        self.assertEqual(self.last().total, Decimal("43.00"))

    def test_refund_follows_the_remaining_items(self):
        self.sell()
        sale = self.last()
        item = sale.items.get(product=self.rice)
        self.client.post(reverse("refund_sale", args=[sale.pk]), {"items": [str(item.pk)], f"qty_{item.pk}": "1", "reason": "x"})
        sale.refresh_from_db()
        self.assertEqual(sale.subtotal, Decimal("20.00"))
        amounts = {c.name: c.amount for c in sale.charges.all()}
        self.assertEqual(amounts, {"VAT": Decimal("3.00"), "Levy": Decimal("0.50"), "Loyalty": Decimal("2.00")})
        self.assertEqual(sale.total, Decimal("21.50"))

    def test_checkout_page_ticks_everything_by_default_and_profile_can_switch_it_off(self):
        html = self.client.get(reverse("sales")).content.decode()
        self.assertEqual(html.count('class="td-pill active"'), 3)     # VAT, Levy and Loyalty (the "None" chips are off)
        self.assertIn('name="charges_mode"', html)
        self.business.auto_apply_charges = False
        self.business.save()
        html = self.client.get(reverse("sales")).content.decode()
        self.assertEqual(html.count('class="td-pill active"'), 2)     # only the "No Tax" and "None" chips
