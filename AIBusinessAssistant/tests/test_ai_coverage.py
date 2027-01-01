"""The assistant answers most questions about every area of the app from the business's own records, with no
AI provider, and keeps money/staff/supplier topics for managers."""
import datetime
from decimal import Decimal
from unittest import mock

from django.test import TestCase
from django.utils import timezone

from accounts.models import AuditLog
from dashboard.services.ai.ai import analyze_with_ai, answer_business_data_from_db
from dashboard.services.ai.direct_answers import REFUSAL
from inventory.models import (InventoryStockHistory, ProductBatch, Purchase, PurchaseOrder, StockTransfer, Supplier,
                              Warehouse)
from sales.models import Customer, Discount, Sale, SaleItem, Tax

from .helpers import make_product, make_tenant
from .test_rbac import add_staff


def sale(biz, total, cost_profit="0", method="Cash", status="Completed", customer=None, product=None, days_ago=0):
    s = Sale.objects.create(business=biz, status=status, total=Decimal(total), payment_method=method, customer=customer)
    if days_ago:
        Sale.objects.filter(pk=s.pk).update(created_at=timezone.now() - datetime.timedelta(days=days_ago))
    if product:
        SaleItem.objects.create(sale=s, product=product, quantity=1, price=Decimal(total),
                                cost_price=Decimal(total) - Decimal(cost_profit))     # profit = price - cost on save
    return s


class Base(TestCase):
    def setUp(self):
        self.owner, self.biz = make_tenant("cva")
        self.other_owner, self.other = make_tenant("cvb")

    def ask(self, text, manager=True, business=None):
        return answer_business_data_from_db(business or self.biz, text, manager)


class HowToTests(Base):
    def test_guidance_for_every_area(self):
        cases = {
            "how do I add a product": "Add product", "how do I refund a sale": "Refund", "how can I print a receipt": "Receipt",
            "how do I create a purchase order": "New purchase order", "how do I receive goods": "Goods receipts",
            "how do I record a purchase": "New purchase", "how do I add a supplier": "Add supplier",
            "how do I track expiry dates": "Expiry tracking", "how do I restock a product": "Restock",
            "how do I move stock between warehouses": "New transfer", "where can I print barcode labels": "Print labels",
            "how do I add staff": "Add staff", "how do I add a tax": "Add tax", "how do I set up a discount": "Add discount",
            "how do I change my password": "Change password", "how do I use voice commands": "Alt+Shift+K",
            "how do I make a sale": "Point of sale", "how do I add a customer": "Add customer",
        }
        for question, expected in cases.items():
            self.assertIn(expected, self.ask(question), question)

    def test_help_is_open_to_every_role(self):
        self.assertIn("Add staff", self.ask("how do I add staff", manager=False))

    def test_advice_questions_still_go_to_the_advisor(self):
        self.assertIsNone(self.ask("how can I increase sales this month"))


class DataTopicTests(Base):
    def test_profit_for_periods(self):
        p = make_product(self.biz, "Soap")
        sale(self.biz, "100.00", "30.00", product=p)
        sale(self.biz, "50.00", "10.00", product=p, days_ago=1)
        sale(self.biz, "999.00", "999.00", status="Proforma", product=p)
        sale(self.other, "500.00", "500.00", product=make_product(self.other, "F"))
        today = self.ask("what is my profit today")
        self.assertIn("GH¢30.00", today)
        self.assertIn("30.0% of sales", today)
        self.assertIn("GH¢10.00", self.ask("profit yesterday"))
        self.assertIn("GH¢40.00", self.ask("what is my total profit all time"))
        # On the 1st of a month, "yesterday" already belongs to last month.
        from django.utils import timezone
        now = timezone.localtime()
        yesterday_in_last_month = (now - timezone.timedelta(days=1)).month != now.month
        self.assertIn("GH¢10.00" if yesterday_in_last_month else "GH¢0.00", self.ask("profit last month"))

    def test_last_week_and_last_month_sales_use_the_right_period(self):
        sale(self.biz, "70.00", days_ago=8)
        sale(self.biz, "5.00")
        text = self.ask("sales last week")
        self.assertIn("Last week", text)
        self.assertNotIn("Today", text)
        self.assertIn("Last month", self.ask("sales last month"))

    def test_refunds(self):
        sale(self.biz, "40.00", status="Refunded")
        sale(self.biz, "60.00", status="Partially Refunded")
        sale(self.biz, "100.00")
        text = self.ask("how many refunds today")
        self.assertIn("Fully refunded sales: 1 (worth GH¢40.00)", text)
        self.assertIn("Partly refunded sales: 1 (worth GH¢60.00)", text)

    def test_payment_methods_and_top_customers(self):
        ama = Customer.objects.create(business=self.biz, full_name="Ama")
        kofi = Customer.objects.create(business=self.biz, full_name="Kofi")
        sale(self.biz, "30.00", method="Cash", customer=ama)
        sale(self.biz, "90.00", method="Mobile Money", customer=kofi)
        pay = self.ask("sales by payment method today")
        self.assertLess(pay.index("Mobile Money"), pay.index("Cash"))
        top = self.ask("who are my top customers")
        self.assertLess(top.index("Kofi"), top.index("Ama"))

    def test_customers_are_open_to_every_role_and_scoped(self):
        Customer.objects.create(business=self.biz, full_name="Ama", phone="0244")
        Customer.objects.create(business=self.other, full_name="Foreign")
        self.assertIn("1 customer", self.ask("how many customers do I have", manager=False))
        latest = self.ask("show my latest customers", manager=False)
        self.assertIn("Ama (0244)", latest)
        self.assertNotIn("Foreign", latest)

    def test_expiry(self):
        p = make_product(self.biz, "Syrup")
        today = timezone.localdate()
        for days, num in ((-3, "OLD"), (5, "SOON"), (90, "LATER")):
            ProductBatch.objects.create(business=self.biz, product=p, quantity=4, initial_quantity=4, batch_number=num,
                                        expiry_date=today + datetime.timedelta(days=days))
        text = self.ask("which products are about to expire", manager=False)
        self.assertIn("expired 3 day(s) ago", text)
        self.assertIn("expires in 5 day(s)", text)
        self.assertNotIn("LATER", text)
        self.assertIn("No expiry batches", self.ask("anything expired?", business=self.other))

    def test_suppliers_purchases_and_what_we_owe(self):
        s = Supplier.objects.create(business=self.biz, name="Acme", phone="020")
        Purchase.objects.create(business=self.biz, supplier=s, reference_number="P1", purchase_order_number="PO-A1", total_cost=Decimal("500"),
                                paid_amount=Decimal("200"), payment_status="partial", status="ordered")
        Purchase.objects.create(business=self.biz, supplier=s, reference_number="P2", purchase_order_number="PO-A2", total_cost=Decimal("900"),
                                paid_amount=Decimal("0"), payment_status="pending", status="draft")      # draft: not owed
        Purchase.objects.create(business=self.biz, supplier=s, reference_number="P3", purchase_order_number="PO-A3", total_cost=Decimal("100"),
                                paid_amount=Decimal("100"), payment_status="paid", status="received")
        Supplier.objects.create(business=self.other, name="Foreign Ltd")
        self.assertIn("GH¢300.00", self.ask("how much do I owe suppliers"))
        listing = self.ask("list my suppliers")
        self.assertIn("Acme (020)", listing)
        self.assertNotIn("Foreign", listing)
        self.assertIn("1 active supplier", self.ask("how many suppliers do I have"))
        self.assertIn("P3", self.ask("show my latest purchases"))

    def test_purchase_orders_counts_for_all_details_for_managers(self):
        s = Supplier.objects.create(business=self.biz, name="Acme")
        PurchaseOrder.objects.create(business=self.biz, supplier=s, status="issued", reference_number="PO-1")
        PurchaseOrder.objects.create(business=self.biz, supplier=s, status="received", reference_number="PO-2")
        staff_view = self.ask("pending purchase orders", manager=False)
        self.assertIn("Open purchase orders: 1", staff_view)
        self.assertNotIn("PO-1", staff_view)
        self.assertIn("PO-1 - Acme", self.ask("pending purchase orders"))

    def test_staff_warehouses_taxes_discounts(self):
        add_staff(self.biz, "Cashier", "ccx")
        Warehouse.objects.create(business=self.biz, name="Main store", is_default=True, location="Accra")
        StockTransfer.objects.create(business=self.biz, status="in_transit",
                                     source_warehouse=Warehouse.objects.get(name="Main store"),
                                     destination_warehouse=Warehouse.objects.create(business=self.biz, name="Branch"))
        Tax.objects.create(business=self.biz, name="VAT", tax_percentage=Decimal("15"))
        Tax.objects.create(business=self.biz, name="Old", tax_percentage=Decimal("1"), active=False)
        today = timezone.localdate()
        Discount.objects.create(business=self.biz, name="Xmas", percentage=Decimal("10"), start_date=today, end_date=today)
        Discount.objects.create(business=self.biz, name="Expired", percentage=Decimal("5"), start_date=today - datetime.timedelta(days=9), end_date=today - datetime.timedelta(days=2))
        self.assertIn("Cashier: 1", self.ask("how many staff do I have"))
        wh = self.ask("show my warehouses", manager=False)
        self.assertIn("Main store (default) - Accra", wh)
        self.assertIn("1 in transit", wh)
        tax = self.ask("what tax do I charge", manager=False)
        self.assertIn("VAT: 15.00%", tax)
        self.assertNotIn("Old", tax)
        self.assertNotIn("Xmas", tax)                      # asked about tax only
        disc = self.ask("any discounts running", manager=False)
        self.assertIn("Xmas: 10.00%", disc)
        self.assertNotIn("Expired", disc)

    def test_stock_movements_activity_and_summary(self):
        p = make_product(self.biz, "Soap", stock=10)
        InventoryStockHistory.objects.create(business=self.biz, inventory=p, previous_stock=10, quantity=5, new_stock=15, action_type="restock")
        AuditLog.objects.create(user=self.owner, action="Sale Completed", description="x")
        AuditLog.objects.create(user=self.other_owner, action="Foreign Action", description="y")
        self.assertIn("Soap: +5 (Restock), 10 to 15", self.ask("show recent stock movements"))
        activity = self.ask("what is the recent activity")
        self.assertIn("Sale Completed", activity)
        self.assertNotIn("Foreign Action", activity)
        sale(self.biz, "80.00", "20.00", product=p)
        summary = self.ask("summary")
        self.assertIn("GH¢80.00", summary)
        self.assertIn("GH¢20.00", summary)


class RoleLimitTests(Base):
    def setUp(self):
        super().setUp()
        self.cashier = add_staff(self.biz, "Cashier", "cvcash")

    def test_money_staff_supplier_and_activity_topics_are_refused_for_non_managers(self):
        for q in ("what is my profit today", "how many refunds", "sales by payment method", "top customers", "list my suppliers",
                  "how much do I owe suppliers", "how many staff do I have", "recent stock movements", "recent activity", "summary",
                  "what are my sales today", "what is my inventory value", "sales last week"):
            self.assertEqual(self.ask(q, manager=False), REFUSAL, q)

    def test_stock_questions_still_work_for_non_managers(self):
        low = make_product(self.biz, "Nearly Gone", stock=1)
        low.minimum_stock = 5
        low.save()
        self.assertIn("Nearly Gone", self.ask("what is low stock", manager=False))
        self.assertIn("1 inventory products", self.ask("how many products do I have", manager=False))

    def test_provider_is_never_called_for_these_questions_or_for_a_cashiers_data_questions(self):
        sale(self.biz, "10.00")
        with mock.patch("groq.Groq", side_effect=AssertionError("provider must not be called")):
            for q in ("how do I add a product", "what is my profit today", "list my suppliers", "any discounts running"):
                self.assertTrue(analyze_with_ai(self.biz, q, self.owner))
            # a cashier asking a data question that needs the AI path gets the refusal, not business context
            reply = analyze_with_ai(self.biz, "which product made the most revenue overall", self.cashier)
        self.assertEqual(reply, REFUSAL)

    def test_manager_gets_the_same_answers_a_cashier_is_refused(self):
        sale(self.biz, "100.00", "40.00", product=make_product(self.biz, "Soap"))
        self.assertIn("GH¢40.00", analyze_with_ai(self.biz, "what is my profit today", self.owner))
        self.assertEqual(analyze_with_ai(self.biz, "what is my profit today", self.cashier), REFUSAL)


class ReplySourceTests(Base):
    """The chat API says where each answer came from so the page can label it."""

    def post(self, user, text):
        from django.urls import reverse
        self.client.force_login(user)
        return self.client.post(reverse("ai-chat"), {"message": text}, content_type="application/json").json()

    def test_records_restricted_and_provider_sources(self):
        cashier = add_staff(self.biz, "Cashier", "srccash")
        self.assertEqual(self.post(self.owner, "how do I add a product")["source"], "records")
        self.assertEqual(self.post(self.owner, "what is my profit today")["source"], "records")
        self.assertEqual(self.post(cashier, "what is my profit today")["source"], "restricted")
        with mock.patch("dashboard.services.ai.ai.answer_business_data_from_db", return_value=None), \
                mock.patch("dashboard.services.ai.ai.detect_ai_mode", return_value="general_mode"):
            self.assertEqual(self.post(self.owner, "tell me a joke")["source"], "ai")
