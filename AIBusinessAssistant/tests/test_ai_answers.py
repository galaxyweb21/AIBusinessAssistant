"""The assistant's operational answers come straight from the database. These tests pin the numbers and the
tenant isolation, and prove a data question never depends on the AI provider being reachable."""
import datetime
from decimal import Decimal
from unittest import mock

from django.test import TestCase
from django.utils import timezone

from dashboard.services.ai.ai import analyze_with_ai, answer_business_data_from_db, detect_ai_mode, is_data_question
from sales.models import Sale, SaleItem

from .helpers import make_product, make_tenant


def make_sale(business, total, paid=None, status="Completed", days_ago=0):
    sale = Sale.objects.create(business=business, status=status, total=Decimal(total),
                               amount_paid=Decimal(paid if paid is not None else total))
    if days_ago:
        Sale.objects.filter(pk=sale.pk).update(created_at=timezone.now() - datetime.timedelta(days=days_ago))
    return sale


class AiDatabaseAnswerTests(TestCase):
    def setUp(self):
        self.owner, self.biz = make_tenant("aia")
        self.other_owner, self.other = make_tenant("aib")

    def ask(self, text, business=None):
        return answer_business_data_from_db(business or self.biz, text)

    def test_todays_sales_counts_only_completed_sales_of_this_business_today(self):
        make_sale(self.biz, "100.00", "80.00")
        make_sale(self.biz, "50.00")
        make_sale(self.biz, "999.00", status="Pending")        # not completed
        make_sale(self.biz, "777.00", days_ago=1)              # not today
        make_sale(self.other, "5000.00")                       # another business
        text = self.ask("what are my sales today")
        self.assertIn("GH¢150.00", text)
        self.assertIn("Completed transactions: 2", text)
        self.assertIn("GH¢130.00", text)                       # amount recorded as paid
        self.assertNotIn("5,000", text)

    def test_yesterday_and_how_many(self):
        make_sale(self.biz, "70.00", days_ago=1)
        make_sale(self.biz, "10.00")
        self.assertIn("GH¢70.00", self.ask("sales yesterday"))
        counted = self.ask("how many sales today")
        self.assertIn("Completed transactions: 1", counted)

    def test_this_month_includes_earlier_days_of_the_month(self):
        today = timezone.localdate()
        make_sale(self.biz, "40.00")
        if today.day > 1:
            make_sale(self.biz, "60.00", days_ago=today.day - 1)        # the 1st of this month
            self.assertIn("GH¢100.00", self.ask("sales this month"))
        else:
            self.assertIn("GH¢40.00", self.ask("sales this month"))

    def test_no_sales_gives_a_zero_summary_not_an_error(self):
        self.assertIn("GH¢0.00", self.ask("revenue today"))

    def test_advice_questions_are_left_to_the_advisor(self):
        make_sale(self.biz, "100.00")
        for q in ("how can I increase sales", "marketing ideas for my shop", "any business idea for me", "   "):
            self.assertIsNone(self.ask(q), q)

    def test_low_and_out_of_stock_lists_are_scoped_and_exact(self):
        low = make_product(self.biz, "Nearly Gone", stock=2)
        low.minimum_stock = 5
        low.save()
        make_product(self.biz, "Plenty", stock=50)
        make_product(self.biz, "Gone", stock=0)
        foreign = make_product(self.other, "Foreign Low", stock=1)
        foreign.minimum_stock = 9
        foreign.save()
        lows = self.ask("which products are low stock")
        self.assertIn("Nearly Gone", lows)
        self.assertNotIn("Plenty", lows)
        self.assertNotIn("Foreign Low", lows)
        self.assertNotIn("Gone:", lows.replace("Nearly Gone", ""))      # out-of-stock is a different list
        outs = self.ask("what is out of stock")
        self.assertIn("Gone: 0 in stock", outs)
        self.assertNotIn("Nearly Gone", outs)

    def test_empty_stock_list_and_product_count_and_value(self):
        self.assertIn("No matching products", self.ask("low stock"))
        make_product(self.biz, "A", stock=3, cost="2.00")
        make_product(self.biz, "B", stock=2, cost="5.00")
        make_product(self.other, "C", stock=100, cost="100.00")
        self.assertIn("2 inventory products", self.ask("how many products do I have"))
        self.assertIn("GH¢16.00", self.ask("what is my inventory value"))

    def test_best_sellers_ranked_and_scoped(self):
        a, b = make_product(self.biz, "Alpha"), make_product(self.biz, "Beta")
        sale = make_sale(self.biz, "10.00")
        SaleItem.objects.create(sale=sale, product=a, quantity=2, price=Decimal("1.00"))
        SaleItem.objects.create(sale=sale, product=b, quantity=7, price=Decimal("1.00"))
        text = self.ask("what are my best selling products")
        self.assertLess(text.index("Beta"), text.index("Alpha"))
        self.assertIn("7 sold", text)
        self.assertIn("cannot be calculated", self.ask("top selling items", self.other))

    def test_unrelated_question_returns_none(self):
        self.assertIsNone(self.ask("tell me a joke"))


class AiRoutingTests(TestCase):
    def test_classifiers(self):
        self.assertTrue(is_data_question("how many products are low in stock"))
        self.assertFalse(is_data_question("tell me a joke"))
        self.assertEqual(detect_ai_mode("any profitable business ideas in ghana"), detect_ai_mode("what business can i start"))

    def test_data_question_never_calls_the_provider(self):
        owner, biz = make_tenant("aic")
        make_sale(biz, "25.00")
        with mock.patch("dashboard.services.ai.ai.client", create=True) as provider:
            provider.chat.completions.create.side_effect = RuntimeError("provider down")
            reply = analyze_with_ai(biz, "what are my sales today", owner)
        self.assertIn("GH¢25.00", reply)
        provider.chat.completions.create.assert_not_called()


class InvoiceNumberTests(TestCase):
    """Invoice numbers are unique across every business; shared initials must not block a sale."""

    def test_businesses_with_the_same_initials_can_both_sell_on_the_same_day(self):
        _, a = make_tenant("inva")
        _, b = make_tenant("invb")
        a.name, b.name = "Alpha Foods", "Apex Fabrics"            # both become "AF"
        a.save()
        b.save()
        numbers = {Sale.objects.create(business=x, status="Completed", total=1).invoice_number for x in (a, b, a, b)}
        self.assertEqual(len(numbers), 4)
        self.assertTrue(all(n.startswith("INV-AF-") for n in numbers))

    def test_format_and_sequence_are_unchanged_for_a_single_business(self):
        _, a = make_tenant("invc")
        a.name = "Corner Shop"
        a.save()
        first = Sale.objects.create(business=a, status="Completed", total=1).invoice_number
        second = Sale.objects.create(business=a, status="Completed", total=1).invoice_number
        today = timezone.now().strftime("%Y%m%d")
        self.assertEqual(first, f"INV-CS-{today}-0001")
        self.assertEqual(second, f"INV-CS-{today}-0002")

    def test_an_explicit_invoice_number_is_kept(self):
        _, a = make_tenant("invd")
        sale = Sale.objects.create(business=a, status="Completed", total=1, invoice_number="CUSTOM-1")
        self.assertEqual(sale.invoice_number, "CUSTOM-1")
