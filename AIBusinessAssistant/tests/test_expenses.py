"""Expenses: recording them, what they do to profit and to the cash the till should hold."""
from decimal import Decimal

from django.test import TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from sales import reports, till
from sales.models import Expense, ExpenseCategory, Sale

from .helpers import PASSWORD, make_product, make_tenant
from .test_rbac import add_staff

D = Decimal


class ExpenseBase(TestCase):
    def setUp(self):
        self.user, self.business = make_tenant("exp")
        self.client.login(username=self.user.username, password=PASSWORD)
        self.today = timezone.localdate()

    def add(self, **fields):
        data = {"description": "Shop rent", "amount": "500.00", "date": self.today.isoformat(), "payment_method": "Cash"}
        data.update(fields)
        return self.client.post(reverse("expense_create"), data)


class RecordingTests(ExpenseBase):
    def test_adding_an_expense_with_a_new_category(self):
        response = self.add(new_category="Rent")
        self.assertRedirects(response, reverse("expense_list"))
        expense = Expense.objects.get(business=self.business)
        self.assertEqual((expense.amount, expense.category.name, expense.created_by), (D("500.00"), "Rent", self.user))
        self.add(description="More rent", new_category="rent")                  # same category, any capitals
        self.assertEqual(ExpenseCategory.objects.filter(business=self.business, name__iexact="rent").count(), 1)

    def test_page_lists_default_categories_and_the_expense(self):
        self.add()
        html = self.client.get(reverse("expense_list")).content.decode()
        self.assertIn("Shop rent", html)
        self.assertTrue(ExpenseCategory.objects.filter(business=self.business, name="Transport").exists())

    def test_amount_must_be_more_than_zero(self):
        self.add(amount="0")
        self.add(amount="-5")
        self.assertEqual(Expense.objects.count(), 0)

    def test_only_cash_can_come_out_of_the_till(self):
        self.add(payment_method="Card", from_till="on")
        self.assertEqual(Expense.objects.count(), 0)

    def test_edit_and_delete(self):
        self.add()
        e = Expense.objects.get()
        self.client.post(reverse("expense_update", args=[e.pk]), {"description": "Rent (Jan)", "amount": "450", "date": self.today.isoformat(),
                                                                  "payment_method": "Cash"})
        e.refresh_from_db()
        self.assertEqual((e.description, e.amount), ("Rent (Jan)", D("450.00")))
        self.assertEqual(self.client.get(reverse("expense_delete", args=[e.pk])).status_code, 405)      # POST only
        self.client.post(reverse("expense_delete", args=[e.pk]))
        self.assertEqual(Expense.objects.count(), 0)

    def test_another_business_cannot_touch_it(self):
        self.add()
        e = Expense.objects.get()
        other_user, _ = make_tenant("exp2")
        self.client.logout()
        self.client.login(username=other_user.username, password=PASSWORD)
        self.assertEqual(self.client.get(reverse("expense_update", args=[e.pk])).status_code, 404)
        self.assertEqual(self.client.post(reverse("expense_delete", args=[e.pk])).status_code, 404)
        self.assertEqual(Expense.objects.count(), 1)

    def test_csv_and_filters(self):
        self.add(description="=cmd|calc")
        self.add(description="Fuel", amount="40")
        text = self.client.get(reverse("expense_csv")).content.decode()
        self.assertIn("Fuel", text)
        self.assertNotIn(",=cmd", text)                         # spreadsheet formulas are defused
        shown = self.client.get(reverse("expense_list"), {"search": "fuel"}).content.decode()
        self.assertIn("Fuel", shown)
        self.assertNotIn("calc", shown)


class ProfitTests(ExpenseBase):
    def sell(self):
        product = make_product(self.business, "Soap", stock=10, cost="4.00", price="10.00")
        self.client.post(reverse("sales"), {"payment_method": "Cash", "amount_paid": "100", "sale_type": "Completed",
                                            "charges_mode": "chips", "product_id": [str(product.pk)], "quantity": ["5"]})

    def test_expenses_come_off_profit(self):
        self.sell()                                              # revenue 50, gross profit 30
        self.add(amount="12.50")
        data = reports.build(self.business, self.today, self.today)
        t = data["totals"]
        self.assertEqual((t["profit"], t["expenses"], t["net_profit"]), (D("30.00"), D("12.50"), D("17.50")))
        self.assertEqual(data["by_expense"], [{"name": "Uncategorised", "amount": D("12.50")}])

    def test_only_expenses_in_the_period_count(self):
        self.add(date=(self.today - timezone.timedelta(days=40)).isoformat())
        data = reports.build(self.business, self.today, self.today)
        self.assertEqual(data["totals"]["expenses"], D("0.00"))

    def test_summary_page_and_csv_show_net_profit(self):
        self.sell()
        self.add(amount="10", new_category="Transport")
        html = self.client.get(reverse("sales_summary")).content.decode()
        for text in ("Net profit", "Expenses", "Transport"):
            self.assertIn(text, html)
        csv_text = self.client.get(reverse("sales_summary_csv")).content.decode()
        self.assertIn("Net profit", csv_text)
        self.assertIn("Transport", csv_text)


class TillTests(ExpenseBase):
    def test_cash_paid_from_the_drawer_lowers_what_the_till_should_hold(self):
        product = make_product(self.business, "Soap", stock=10, price="10.00")
        self.client.post(reverse("sales"), {"payment_method": "Cash", "amount_paid": "100", "sale_type": "Completed",
                                            "charges_mode": "chips", "product_id": [str(product.pk)], "quantity": ["5"]})
        start = timezone.now() - timezone.timedelta(hours=1)
        end = timezone.now() + timezone.timedelta(hours=1)
        self.assertEqual(till.expected_by_method(self.business, start, end)["Cash"][1], D("50.00"))
        self.add(amount="15", from_till="on")
        self.add(amount="99")                                   # not from the till: no effect on the drawer
        self.assertEqual(till.expected_by_method(self.business, start, end)["Cash"][1], D("35.00"))
        self.assertEqual(Sale.objects.count(), 1)


@override_settings(RBAC_MODE="enforce")
class AccessTests(ExpenseBase):
    def test_cashiers_cannot_see_or_add_expenses_but_managers_can(self):
        cashier = add_staff(self.business, "Cashier", "cash1")
        manager = add_staff(self.business, "Branch Manager", "mgr1")
        self.client.logout()
        self.client.login(username=cashier.username, password=PASSWORD)
        self.assertEqual(self.client.get(reverse("expense_list")).status_code, 302)
        self.assertEqual(self.add().status_code, 302)
        self.assertEqual(Expense.objects.count(), 0)
        self.client.logout()
        self.client.login(username=manager.username, password=PASSWORD)
        self.assertEqual(self.client.get(reverse("expense_list")).status_code, 200)
