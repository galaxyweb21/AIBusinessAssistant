"""End-of-day till closing: expected per method, blind count, one close after another, permissions, record."""
from datetime import timedelta
from decimal import Decimal

from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from accounts.models import AuditLog
from sales.models import Refund, RefundItem, Sale, SaleItem, TillClosing

from .helpers import PASSWORD, make_product, make_tenant
from .test_rbac import add_staff


class Base(TestCase):
    def setUp(self):
        self.user, self.business = make_tenant("till")
        self.soap = make_product(self.business, "Soap", stock=50, cost="2.00", price="10.00")
        self.client.login(username=self.user.username, password=PASSWORD)

    def sell(self, qty=1, method="Cash", paid="100.00", sale_type="Completed"):
        self.client.post(reverse("sales"), {"payment_method": method, "amount_paid": paid, "sale_type": sale_type,
                                            "product_id": [str(self.soap.pk)], "quantity": [str(qty)]})
        return Sale.objects.filter(business=self.business).latest("id")

    def close(self, **counted):
        data = {f"counted_{m}": "0" for m in ("Cash", "Mobile Money", "Card", "Bank Transfer")}
        data.update({f"counted_{k.replace('_', ' ')}": str(v) for k, v in counted.items()})
        return self.client.post(reverse("till_close"), data)

    def last(self):
        return TillClosing.objects.filter(business=self.business).latest("id")


class ExpectedTests(Base):
    def test_change_is_not_counted_and_methods_are_separate(self):
        self.sell(qty=2, method="Cash", paid="50.00")              # 20 kept, 30 change
        self.sell(qty=1, method="Mobile Money", paid="10.00")
        self.close(Cash=20, Mobile_Money=10)
        c = self.last()
        lines = {l.method: l for l in c.lines.all()}
        self.assertEqual(lines["Cash"].expected, Decimal("20.00"))
        self.assertEqual(lines["Mobile Money"].expected, Decimal("10.00"))
        self.assertEqual(lines["Cash"].sales_count, 1)
        self.assertEqual(c.total_expected, Decimal("30.00"))
        self.assertEqual(c.total_difference, 0)

    def test_underpaid_counts_only_what_was_received(self):
        self.sell(qty=2, paid="5.00")
        self.close(Cash=5)
        self.assertEqual(self.last().total_expected, Decimal("5.00"))

    def test_proforma_and_refunded_sales_do_not_count(self):
        self.sell(sale_type="Proforma")
        sale = self.sell(qty=1, paid="10.00")
        item = SaleItem.objects.get(sale=sale)
        self.client.post(reverse("refund_sale", args=[sale.pk]), {"items": [item.pk], f"qty_{item.pk}": "1", "reason": "x"})
        self.close()
        self.assertEqual(self.last().total_expected, 0)

    def test_partial_refund_leaves_the_remaining_value(self):
        sale = self.sell(qty=3, paid="30.00")
        item = SaleItem.objects.get(sale=sale)
        self.client.post(reverse("refund_sale", args=[sale.pk]), {"items": [item.pk], f"qty_{item.pk}": "1", "reason": "x"})
        self.close(Cash=20)
        self.assertEqual(self.last().total_expected, Decimal("20.00"))

    def test_shortage_and_overage_are_recorded_and_logged(self):
        self.sell(qty=2, paid="20.00")
        self.close(Cash=15)
        c = self.last()
        self.assertEqual(c.total_difference, Decimal("-5.00"))
        self.assertIn("SHORT by 5.00", AuditLog.objects.get(action="Till Closed").description)
        self.sell(qty=1, paid="10.00")
        self.close(Cash=12)
        self.assertEqual(self.last().total_difference, Decimal("2.00"))
        self.assertIn("OVER by 2.00", AuditLog.objects.filter(action="Till Closed").latest("id").description)

    def test_refund_of_an_earlier_period_sale_comes_off_this_period(self):
        sale = self.sell(qty=2, paid="20.00")
        self.close(Cash=20)
        item = SaleItem.objects.get(sale=sale)
        self.client.post(reverse("refund_sale", args=[sale.pk]), {"items": [item.pk], f"qty_{item.pk}": "1", "reason": "x"})
        self.close()
        self.assertEqual(self.last().total_expected, Decimal("-10.00"))


class SequenceTests(Base):
    def test_each_close_starts_where_the_last_ended_and_nothing_is_counted_twice(self):
        self.sell(qty=1, paid="10.00")
        self.close(Cash=10)
        first = self.last()
        self.sell(qty=2, paid="20.00")
        self.close(Cash=20)
        second = self.last()
        self.assertEqual(second.period_start, first.period_end)
        self.assertEqual(second.total_expected, Decimal("20.00"))
        self.assertNotEqual(first.reference, second.reference)

    def test_first_close_starts_at_the_beginning_of_today(self):
        old = self.sell(qty=1, paid="10.00")
        Sale.objects.filter(pk=old.pk).update(created_at=timezone.now() - timedelta(days=2))
        self.sell(qty=3, paid="30.00")
        self.close(Cash=30)
        self.assertEqual(self.last().total_expected, Decimal("30.00"))

    def test_bad_amounts_are_refused_and_nothing_is_saved(self):
        for bad in ("abc", "-5", "nan", "1e999"):
            self.client.post(reverse("till_close"), {"counted_Cash": bad})
        self.assertFalse(TillClosing.objects.exists())

    def test_the_form_does_not_show_what_is_expected(self):
        self.sell(qty=2, paid="20.00")
        page = self.client.get(reverse("till_close")).content.decode()
        self.assertNotIn("20.00", page)

    def test_other_business_sales_are_not_included(self):
        other_user, other = make_tenant("elsewhere")
        Sale.objects.create(business=other, payment_method="Cash", total=500, amount_paid=500, status="Completed")
        self.close()
        self.assertEqual(self.last().total_expected, 0)


class AccessTests(Base):
    def test_cashier_can_close_and_open_own_but_not_the_history(self):
        add_staff(self.business, "Cashier", "till1")
        c = self.__class__.client_class()
        c.login(username="till1", password=PASSWORD)
        self.assertEqual(c.get(reverse("till_close")).status_code, 200)
        c.post(reverse("till_close"), {"counted_Cash": "0"})
        mine = TillClosing.objects.get(closed_by__username="till1")
        self.assertEqual(c.get(reverse("till_closing_detail", args=[mine.pk])).status_code, 200)
        from django.test import override_settings
        with override_settings(RBAC_MODE="enforce"):
            self.assertEqual(c.get(reverse("till_closing_list")).status_code, 302)
            self.assertEqual(c.get(reverse("till_closing_csv", args=[mine.pk])).status_code, 302)
            self.assertEqual(c.get(reverse("till_close")).status_code, 200)

    def test_a_cashier_cannot_open_someone_elses_close(self):
        self.close()
        theirs = self.last()
        add_staff(self.business, "Cashier", "till2")
        c = self.__class__.client_class()
        c.login(username="till2", password=PASSWORD)
        self.assertEqual(c.get(reverse("till_closing_detail", args=[theirs.pk])).status_code, 302)

    def test_another_business_cannot_see_it(self):
        self.close()
        theirs = self.last()
        other_user, other = make_tenant("elsewhere")
        c = self.__class__.client_class()
        c.login(username=other_user.username, password=PASSWORD)
        self.assertEqual(c.get(reverse("till_closing_detail", args=[theirs.pk])).status_code, 404)
        self.assertEqual(c.get(reverse("till_closing_csv", args=[theirs.pk])).status_code, 404)

    def test_csv_and_list_for_management(self):
        self.sell(qty=1, paid="10.00")
        self.close(Cash=10)
        c = self.last()
        self.assertContains(self.client.get(reverse("till_closing_list")), c.reference)
        body = self.client.get(reverse("till_closing_csv", args=[c.pk])).content.decode()
        self.assertIn("Cash,1,10.00,10.00,0.00", body)
