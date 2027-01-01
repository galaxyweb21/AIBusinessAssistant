"""Tax the way the business chose: on top or included, before or after a discount, for every product or by product."""
from decimal import Decimal

from django.urls import reverse

from catalog.models import Category
from sales import reports
from sales.models import Discount, Sale, Tax

from .test_till_integrity import TillBase

D = Decimal


class FlexibleBase(TillBase):
    def setUp(self):
        super().setUp()
        self.vat = Tax.objects.create(business=self.business, name="VAT", tax_percentage=D("15.00"), active=True)
        self.levy = Tax.objects.create(business=self.business, name="Levy", tax_percentage=D("2.50"), active=True)
        self.loyalty = Discount.objects.create(business=self.business, name="Loyalty", percentage=D("10.00"), active=True)

    def configure(self, **fields):
        for key, value in fields.items():
            setattr(self.business, key, value)
        self.business.save()

    def last(self):
        return Sale.objects.filter(business=self.business).latest("id")

    def charges(self, sale):
        return {c.name: c.amount for c in sale.charges.all()}


class PricingModeTests(FlexibleBase):
    def test_default_is_tax_on_top_of_the_full_price(self):
        self.sell()                                              # 2 x 10 + 1 x 20 = 40
        sale = self.last()
        self.assertEqual((sale.tax_amount, sale.discount_amount, sale.total), (D("7.00"), D("4.00"), D("43.00")))
        self.assertFalse(sale.tax_inclusive)

    def test_tax_after_discount(self):
        self.configure(tax_base="after_discount")
        self.sell()
        sale = self.last()                                       # taxable 36: VAT 5.40 + levy 0.90
        self.assertEqual(self.charges(sale), {"VAT": D("5.40"), "Levy": D("0.90"), "Loyalty": D("4.00")})
        self.assertEqual(sale.total, D("42.30"))

    def test_prices_that_include_tax(self):
        self.configure(tax_pricing="inclusive")
        self.sell()
        sale = self.last()                                       # 40 already holds the tax; discount comes off the price
        self.assertTrue(sale.tax_inclusive)
        self.assertEqual(self.charges(sale), {"VAT": D("5.11"), "Levy": D("0.85"), "Loyalty": D("4.00")})
        self.assertEqual((sale.subtotal, sale.tax_amount, sale.total), (D("40.00"), D("5.96"), D("36.00")))

    def test_inclusive_tax_after_discount(self):
        self.configure(tax_pricing="inclusive", tax_base="after_discount")
        self.sell()
        sale = self.last()
        self.assertEqual(self.charges(sale), {"VAT": D("4.60"), "Levy": D("0.77"), "Loyalty": D("4.00")})
        self.assertEqual(sale.total, D("36.00"))

    def test_inclusive_profit_does_not_count_the_tax(self):
        self.configure(tax_pricing="inclusive")
        self.client.post(reverse("sales"), {"payment_method": "Cash", "amount_paid": "100", "sale_type": "Completed",
                                            "charges_mode": "chips", "tax_ids": [str(self.vat.pk)],
                                            "product_id": [str(self.soap.pk)], "quantity": ["1"]})
        sale = self.last()                                       # 10.00 holds 15% VAT: 1.30 of it is tax; cost is 5.00
        self.assertEqual(sale.total, D("10.00"))
        self.assertEqual(sale.total_profit.quantize(D("0.01")), D("3.70"))

    def test_exclusive_receipt_and_inclusive_receipt_wording(self):
        self.configure(tax_pricing="inclusive")
        self.sell()
        html = self.client.get(reverse("pos_receipt", args=[self.last().pk])).content.decode()
        self.assertIn("VAT (15%)", html)
        self.assertIn("included", html)


class ByProductTests(FlexibleBase):
    def setUp(self):
        super().setUp()
        self.configure(tax_by_product=True, auto_apply_charges=True)
        Discount.objects.all().delete()
        self.rice.tax_exempt = True
        self.rice.save()

    def test_exempt_product_is_not_taxed(self):
        self.sell()                                              # soap 2 x 10 taxed, rice 20 exempt
        sale = self.last()
        self.assertEqual(self.charges(sale), {"VAT": D("3.00"), "Levy": D("0.50")})
        self.assertEqual(sale.total, D("43.50"))

    def test_switched_off_taxes_everything(self):
        self.configure(tax_by_product=False)
        self.sell()
        self.assertEqual(self.last().tax_amount, D("7.00"))

    def test_a_tax_limited_to_a_category(self):
        cat = Category.objects.create(business=self.business, name="Food")
        self.rice.category = cat
        self.rice.tax_exempt = False
        self.rice.save()
        self.levy.categories.add(cat)                            # the levy is only charged on food
        self.sell()                                              # soap 20 (VAT only), rice 20 (VAT + levy)
        self.assertEqual(self.charges(self.last()), {"VAT": D("6.00"), "Levy": D("0.50")})

    def test_refunding_the_exempt_item_does_not_take_tax_back(self):
        self.sell()
        sale = self.last()
        item = sale.items.get(product=self.rice)
        self.client.post(reverse("refund_sale", args=[sale.pk]), {"items": [str(item.pk)], f"qty_{item.pk}": "1", "reason": "x"})
        sale.refresh_from_db()
        self.assertEqual((sale.subtotal, sale.tax_amount, sale.total), (D("20.00"), D("3.50"), D("23.50")))

    def test_refunding_the_taxed_item_takes_its_tax_back(self):
        self.sell()
        sale = self.last()
        item = sale.items.get(product=self.soap)
        self.client.post(reverse("refund_sale", args=[sale.pk]), {"items": [str(item.pk)], f"qty_{item.pk}": "2", "reason": "x"})
        sale.refresh_from_db()
        self.assertEqual((sale.subtotal, sale.tax_amount, sale.total), (D("20.00"), D("0.00"), D("20.00")))
        self.assertEqual(self.charges(sale), {"VAT": D("0.00"), "Levy": D("0.00")})


class DiscountRuleTests(FlexibleBase):
    def test_minimum_spend(self):
        self.loyalty.min_spend = D("100.00")
        self.loyalty.save()
        self.sell()                                              # 40 is below the minimum
        self.assertEqual(self.last().discount_amount, D("0.00"))
        self.loyalty.min_spend = D("30.00")
        self.loyalty.save()
        self.sell()
        self.assertEqual(self.last().discount_amount, D("4.00"))

    def test_discount_limited_to_a_category(self):
        cat = Category.objects.create(business=self.business, name="Food")
        self.rice.category = cat
        self.rice.save()
        self.loyalty.categories.add(cat)
        self.sell()                                              # only the rice (20) is discounted
        self.assertEqual(self.last().discount_amount, D("2.00"))

    def test_discount_share_follows_the_items_on_refund(self):
        cat = Category.objects.create(business=self.business, name="Food")
        self.rice.category = cat
        self.rice.save()
        self.loyalty.categories.add(cat)
        self.sell()
        sale = self.last()
        item = sale.items.get(product=self.soap)                 # refunding the undiscounted item keeps the discount
        self.client.post(reverse("refund_sale", args=[sale.pk]), {"items": [str(item.pk)], f"qty_{item.pk}": "2", "reason": "x"})
        sale.refresh_from_db()
        self.assertEqual(sale.discount_amount, D("2.00"))


class QuoteAndEditTests(FlexibleBase):
    def test_quote_matches_the_sale(self):
        self.configure(tax_pricing="inclusive", tax_base="after_discount")
        data = {"charges_mode": "chips", "tax_ids": [str(self.vat.pk), str(self.levy.pk)], "discount_ids": [str(self.loyalty.pk)],
                "product_id": [str(self.soap.pk), str(self.rice.pk)], "quantity": ["2", "1"]}
        quote = self.client.post(reverse("sales_quote"), data).json()
        self.client.post(reverse("sales"), {**data, "payment_method": "Cash", "amount_paid": "100", "sale_type": "Completed"})
        sale = self.last()
        self.assertEqual((quote["subtotal"], quote["tax"], quote["discount"], quote["total"], quote["inclusive"]),
                         (float(sale.subtotal), float(sale.tax_amount), float(sale.discount_amount), float(sale.total), True))
        self.assertEqual([t["name"] for t in quote["taxes"]], ["VAT", "Levy"])

    def test_quote_needs_login_and_post(self):
        self.client.logout()
        self.assertEqual(self.client.post(reverse("sales_quote"), {}).status_code, 302)

    def test_editing_a_sale_keeps_rates_it_was_sold_with(self):
        self.configure(tax_base="after_discount")
        self.sell()
        sale = self.last()
        self.vat.tax_percentage = D("50.00")
        self.vat.save()
        self.client.post(reverse("update_sales", args=[sale.pk]), {"customer": "", "payment_method": "Card", "tax": "",
                                                                  "discount": str(self.loyalty.pk)})
        sale.refresh_from_db()
        self.assertEqual((sale.total, sale.payment_method), (D("42.30"), "Card"))
        self.assertEqual(self.charges(sale)["VAT"], D("5.40"))

    def test_report_lists_each_tax_separately(self):
        self.sell()
        from django.utils import timezone
        today = timezone.localdate()
        data = reports.build(self.business, today, today)
        names = {r["name"]: r["tax"] for r in data["by_tax"]}
        self.assertEqual(names, {"VAT": D("6.00"), "Levy": D("1.00")})


class RegistrationDefaultsTests(FlexibleBase):
    def test_new_business_form_leaves_tax_settings_at_their_defaults(self):
        from business.forms import BusinessForm
        form = BusinessForm()
        for name in ("auto_apply_charges", "tax_pricing", "tax_base", "tax_by_product"):
            self.assertNotIn(name, form.fields)
        self.assertIn("tax_pricing", BusinessForm(instance=self.business).fields)

    def test_the_profile_form_saves_the_choices(self):
        from business.forms import BusinessForm
        form = BusinessForm({"name": self.business.name, "business_type": "Retail", "description": "A shop", "document_language": "en",
                             "tax_pricing": "inclusive", "tax_base": "after_discount", "tax_by_product": "on",
                             "auto_apply_charges": "on"}, instance=self.business)
        self.assertTrue(form.is_valid(), form.errors)
        form.save()
        self.business.refresh_from_db()
        self.assertEqual((self.business.tax_pricing, self.business.tax_base, self.business.tax_by_product),
                         ("inclusive", "after_discount", True))

    def test_the_profile_page_shows_the_tax_choices(self):
        html = self.client.get(reverse("business_profile")).content.decode()
        for text in ("How tax works", "Prices already include the tax", "Tax by product"):
            self.assertIn(text, html)
