"""Customer credit: who owes what, taking payments, credit limits, and the till."""
import uuid
from decimal import Decimal

from django.test import TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from sales import debt, till
from sales.models import CustomerPayment, Sale

from .helpers import PASSWORD, make_customer, make_product, make_tenant
from .test_rbac import add_staff

D = Decimal


class Base(TestCase):
    def setUp(self):
        self.user, self.business = make_tenant("debt")
        self.client.login(username=self.user.username, password=PASSWORD)
        self.product = make_product(self.business, "Soap", stock=100, price="10.00")
        self.ama = make_customer(self.business, "Ama")

    def sell(self, customer=None, qty=5, paid="0", **extra):
        data = {"payment_method": "Cash", "amount_paid": paid, "sale_type": "Completed", "charges_mode": "chips",
                "product_id": [str(self.product.pk)], "quantity": [str(qty)], "pos_token": uuid.uuid4().hex}
        if customer:
            data["customer"] = str(customer.pk)
        data.update(extra)
        return self.client.post(reverse("sales"), data, follow=True)

    def pay(self, customer, amount, method="Cash", **extra):
        return self.client.post(reverse("payment_create", args=[customer.pk]),
                                {"amount": amount, "payment_method": method, **extra}, follow=True)


class BalanceTests(Base):
    def test_unpaid_part_of_a_sale_is_owed(self):
        self.sell(self.ama, qty=5, paid="20")                     # total 50, paid 20
        self.assertEqual(debt.balance(self.ama), D("30.00"))

    def test_fully_paid_and_proforma_sales_owe_nothing(self):
        self.sell(self.ama, qty=2, paid="100")
        self.sell(self.ama, qty=2, paid="0", sale_type="Proforma")
        self.assertEqual(debt.balance(self.ama), D("0.00"))

    def test_payments_reduce_the_balance_and_are_listed(self):
        self.sell(self.ama, qty=5, paid="0")
        self.pay(self.ama, "20")
        self.pay(self.ama, "10", method="Mobile Money")
        self.assertEqual(debt.balance(self.ama), D("20.00"))
        entries = debt.statement(self.ama)
        self.assertEqual([e["kind"] for e in entries], ["sale", "payment", "payment"])
        self.assertEqual(entries[-1]["running"], D("20.00"))

    def test_refunded_sale_does_not_count(self):
        self.sell(self.ama, qty=5, paid="0")
        Sale.objects.update(status="Refunded")
        self.assertEqual(debt.balance(self.ama), D("0.00"))

    def test_debtors_are_per_business(self):
        other_user, other = make_tenant("debt2")
        stranger = make_customer(other, "Stranger")
        Sale.objects.create(business=other, customer=stranger, total=50, amount_paid=0, status="Completed")
        self.sell(self.ama, qty=1, paid="0")
        self.assertEqual([r["customer"] for r in debt.debtors(self.business)], [self.ama])


class PaymentTests(Base):
    def setUp(self):
        super().setUp()
        self.sell(self.ama, qty=5, paid="0")                      # owes 50

    def test_payment_is_recorded_with_a_receipt(self):
        r = self.pay(self.ama, "25", reference="MM123")
        self.assertContains(r, "recorded")
        p = CustomerPayment.objects.get()
        self.assertEqual((p.amount, p.received_by, p.reference), (D("25.00"), self.user, "MM123"))
        receipt = self.client.get(reverse("payment_receipt", args=[p.pk])).content.decode()
        for text in (p.number, "Ama", "25.00"):
            self.assertIn(text, receipt)

    def test_cannot_pay_more_than_owed_or_nothing(self):
        for amount in ("60", "0", "-5", "abc", ""):
            self.pay(self.ama, amount)
        self.assertEqual(CustomerPayment.objects.count(), 0)

    def test_unknown_payment_method_is_refused(self):
        self.pay(self.ama, "10", method="Gold")
        self.assertEqual(CustomerPayment.objects.count(), 0)

    def test_pay_off_in_full_removes_customer_from_debtors(self):
        self.pay(self.ama, "50")
        self.assertEqual(debt.debtors(self.business), [])
        self.assertContains(self.client.get(reverse("debtors")), "Nobody owes anything")

    def test_delete_payment_makes_it_owed_again(self):
        self.pay(self.ama, "50")
        self.client.post(reverse("payment_delete", args=[CustomerPayment.objects.get().pk]))
        self.assertEqual(debt.balance(self.ama), D("50.00"))

    def test_other_business_cannot_see_or_pay(self):
        other_user, _ = make_tenant("debt3")
        self.client.logout()
        self.client.login(username=other_user.username, password=PASSWORD)
        self.assertEqual(self.client.get(reverse("customer_statement", args=[self.ama.pk])).status_code, 404)
        self.assertEqual(self.client.post(reverse("payment_create", args=[self.ama.pk]), {"amount": "5", "payment_method": "Cash"}).status_code, 404)

    def test_pages_and_csv(self):
        html = self.client.get(reverse("debtors")).content.decode()
        self.assertIn("Ama", html)
        self.assertIn("50.00", html)
        self.assertIn("Take a payment", self.client.get(reverse("customer_statement", args=[self.ama.pk])).content.decode())
        csv_text = self.client.get(reverse("debtors_csv")).content.decode()
        self.assertIn("Ama", csv_text)
        self.assertIn("50.00", csv_text)


class CreditLimitTests(Base):
    def test_no_limit_means_no_restriction(self):
        self.sell(self.ama, qty=50, paid="0")
        self.assertEqual(Sale.objects.count(), 1)

    def test_sale_past_the_limit_is_refused_and_nothing_changes(self):
        self.client.post(reverse("customer_credit_limit", args=[self.ama.pk]), {"credit_limit": "60"})
        self.ama.refresh_from_db()
        self.assertEqual(self.ama.credit_limit, D("60.00"))
        self.sell(self.ama, qty=5, paid="0")                      # owes 50, within 60
        r = self.sell(self.ama, qty=5, paid="0")                  # would owe 100
        self.assertContains(r, "limited to 60.00")
        self.assertEqual(Sale.objects.count(), 1)
        self.product.refresh_from_db()
        self.assertEqual(self.product.stock_quantity, 95)

    def test_paying_at_the_till_keeps_a_sale_within_the_limit(self):
        self.client.post(reverse("customer_credit_limit", args=[self.ama.pk]), {"credit_limit": "60"})
        self.sell(self.ama, qty=5, paid="0")
        self.sell(self.ama, qty=5, paid="40")                     # owes 10 more: 60 total, allowed
        self.assertEqual(Sale.objects.count(), 2)

    def test_clearing_and_bad_limits(self):
        url = reverse("customer_credit_limit", args=[self.ama.pk])
        self.client.post(url, {"credit_limit": "60"})
        self.client.post(url, {"credit_limit": "-1"})
        self.ama.refresh_from_db()
        self.assertEqual(self.ama.credit_limit, D("60.00"))
        self.client.post(url, {"credit_limit": ""})
        self.ama.refresh_from_db()
        self.assertIsNone(self.ama.credit_limit)

    def test_unpaid_sale_with_no_customer_says_it_is_not_tracked(self):
        self.assertContains(self.sell(None, qty=1, paid="0"), "will not appear under Debtors")


class TillTests(Base):
    def test_cash_payments_from_customers_count_in_the_drawer(self):
        self.sell(self.ama, qty=5, paid="0")
        start = timezone.now() - timezone.timedelta(hours=1)
        end = timezone.now() + timezone.timedelta(hours=1)
        self.assertEqual(till.expected_by_method(self.business, start, end)["Cash"][1], D("0.00"))
        self.pay(self.ama, "30")
        self.pay(self.ama, "10", method="Mobile Money")
        expected = till.expected_by_method(self.business, start, end)
        self.assertEqual((expected["Cash"][1], expected["Mobile Money"][1]), (D("30.00"), D("10.00")))


@override_settings(RBAC_MODE="enforce")
class AccessTests(Base):
    def test_roles(self):
        self.sell(self.ama, qty=1, paid="0")
        cashier = add_staff(self.business, "Cashier", "cash9")
        self.client.logout()
        self.client.login(username=cashier.username, password=PASSWORD)
        self.assertEqual(self.client.get(reverse("debtors")).status_code, 200)
        self.assertEqual(self.pay(self.ama, "5").status_code, 200)
        self.assertEqual(CustomerPayment.objects.count(), 1)
        pay = CustomerPayment.objects.get()
        self.assertEqual(self.client.post(reverse("payment_delete", args=[pay.pk])).status_code, 302)   # manager-only
        self.assertEqual(CustomerPayment.objects.count(), 1)
        self.client.post(reverse("customer_credit_limit", args=[self.ama.pk]), {"credit_limit": "1"})
        self.ama.refresh_from_db()
        self.assertIsNone(self.ama.credit_limit)


class ReminderTests(Base):
    def setUp(self):
        super().setUp()
        self.ama.phone, self.ama.email = "0244123456", "ama@example.com"
        self.ama.save()
        self.sell(self.ama, qty=5, paid="0")                      # owes 50

    def test_phone_numbers_become_international_links(self):
        from sales import reminders
        self.assertEqual(reminders.phone_digits("0244123456"), "233244123456")
        self.assertEqual(reminders.phone_digits("+44 7700 900123"), "447700900123")
        self.assertEqual(reminders.phone_digits("00233244123456"), "233244123456")
        self.assertEqual(reminders.phone_digits("12"), "")
        self.assertEqual(reminders.phone_digits(""), "")
        link = reminders.whatsapp_link(self.ama, D("50.00"), self.business)
        self.assertTrue(link.startswith("https://wa.me/233244123456?text="))
        self.assertIn("50.00", link)

    def test_debtors_page_has_sms_and_whatsapp_links(self):
        html = self.client.get(reverse("debtors")).content.decode()
        self.assertIn("sms:+233244123456?body=", html)
        self.assertIn("https://wa.me/233244123456", html)

    def test_email_reminder_is_sent_once_a_day_and_logged(self):
        from django.core import mail
        from accounts.models import AuditLog
        self.client.post(reverse("debtor_remind", args=[self.ama.pk]))
        self.assertEqual(len(mail.outbox), 1)
        self.assertEqual(mail.outbox[0].to, ["ama@example.com"])
        self.assertIn("50.00", mail.outbox[0].body)
        r = self.client.post(reverse("debtor_remind", args=[self.ama.pk]), follow=True)
        self.assertEqual(len(mail.outbox), 1)
        self.assertContains(r, "already reminded")
        self.assertEqual(AuditLog.objects.filter(action="Debtor Reminder").count(), 1)

    def test_customer_without_email_or_debt_gets_nothing(self):
        from django.core import mail
        self.ama.email = ""
        self.ama.save()
        self.assertContains(self.client.post(reverse("debtor_remind", args=[self.ama.pk]), follow=True), "no email address")
        self.ama.email = "ama@example.com"
        self.ama.save()
        self.pay(self.ama, "50")
        self.client.post(reverse("debtor_remind", args=[self.ama.pk]))
        self.assertEqual(len(mail.outbox), 0)

    def test_email_all_skips_those_without_email_and_recent_ones(self):
        from django.core import mail
        kofi = make_customer(self.business, "Kofi")
        self.sell(kofi, qty=1, paid="0")
        self.client.post(reverse("debtors_remind_all"))
        self.assertEqual(len(mail.outbox), 1)                      # Kofi has no email
        r = self.client.post(reverse("debtors_remind_all"), follow=True)
        self.assertEqual(len(mail.outbox), 1)                      # Ama was reminded today
        self.assertContains(r, "0 reminder")

    def test_a_broken_mail_server_does_not_break_the_page(self):
        from unittest import mock
        with mock.patch("sales.reminders.send_mail", side_effect=OSError("down")):
            r = self.client.post(reverse("debtor_remind", args=[self.ama.pk]), follow=True)
        self.assertContains(r, "could not be sent")

    def test_other_business_cannot_remind(self):
        other_user, _ = make_tenant("debt4")
        self.client.logout()
        self.client.login(username=other_user.username, password=PASSWORD)
        self.assertEqual(self.client.post(reverse("debtor_remind", args=[self.ama.pk])).status_code, 404)


class DashboardCardTests(Base):
    def test_card_shows_totals_and_top_debtors(self):
        self.sell(self.ama, qty=5, paid="0")
        html = self.client.get(reverse("index")).content.decode()
        self.assertIn("Owed by customers", html)
        self.assertIn("50.00", html)
        self.assertIn("Ama", html)

    def test_card_with_nobody_owing(self):
        self.assertIn("Nobody owes anything", self.client.get(reverse("index")).content.decode())


class AutomaticReminderTests(Base):
    """Weekly reminder emails through the background job queue."""

    def setUp(self):
        super().setUp()
        import datetime
        self.ama.email = "ama@example.com"
        self.ama.save()
        self.sell(self.ama, qty=5, paid="0")                          # owes 50
        # a Monday at 10:00 local time (after the 09:00 send time)
        self.monday = timezone.make_aware(datetime.datetime(2027, 1, 4, 10, 0))
        Sale.objects.update(created_at=timezone.now() - timezone.timedelta(days=10))       # a 10 day old debt

    def switch_on(self, **extra):
        data = {"enabled": "on", "weekday": "0", "min_days_owed": "7", **extra}
        return self.client.post(reverse("debtor_reminder_settings"), data, follow=True)

    def tick(self, when=None):
        from accounts import jobs
        from django.core import mail
        jobs.tick(when or self.monday)
        return mail.outbox

    def test_off_by_default_sends_nothing(self):
        self.assertEqual(self.tick(), [])

    def test_on_sends_once_on_the_chosen_day_after_the_time(self):
        self.switch_on()
        import datetime
        early = timezone.make_aware(datetime.datetime(2027, 1, 4, 8, 0))
        self.assertEqual(self.tick(early), [])                            # before 09:00
        tuesday = timezone.make_aware(datetime.datetime(2027, 1, 5, 10, 0))
        self.assertEqual(self.tick(tuesday), [])                          # wrong day
        outbox = self.tick()
        self.assertEqual(len(outbox), 1)
        self.assertEqual(outbox[0].to, ["ama@example.com"])
        self.assertEqual(len(self.tick()), 1)                             # same day again: the job is not repeated

    def test_young_debts_and_recently_reminded_customers_are_skipped(self):
        self.switch_on(min_days_owed="30")
        self.assertEqual(self.tick(), [])                                 # only 10 days old
        self.switch_on(min_days_owed="7")
        from django.core import mail
        self.client.post(reverse("debtor_remind", args=[self.ama.pk]))    # reminded by hand just now
        mail.outbox.clear()
        from sales import reminders
        from sales.models import DebtorReminderSetting
        result = reminders.run_for(self.business, DebtorReminderSetting.objects.get(), now=timezone.now() + timezone.timedelta(days=2))
        self.assertIn("0 emailed", result)
        self.assertIn("1 reminded recently", result)
        result = reminders.run_for(self.business, DebtorReminderSetting.objects.get(), now=timezone.now() + timezone.timedelta(days=7))
        self.assertIn("1 emailed", result)

    def test_customers_without_email_are_counted_not_emailed(self):
        from sales import reminders
        from sales.models import DebtorReminderSetting
        self.ama.email = ""
        self.ama.save()
        self.switch_on()
        result = reminders.run_for(self.business, DebtorReminderSetting.objects.get())
        self.assertIn("0 emailed", result)
        self.assertIn("1 with no email", result)

    def test_a_failing_mail_server_is_counted_and_the_run_still_finishes(self):
        from unittest import mock
        from sales import reminders
        from sales.models import DebtorReminderSetting
        self.switch_on()
        with mock.patch("sales.reminders.send_email", side_effect=OSError("down")):
            result = reminders.run_for(self.business, DebtorReminderSetting.objects.get())
        self.assertIn("1 failed", result)

    def test_run_is_recorded_and_logged_without_a_user(self):
        from accounts.models import AuditLog
        from sales.models import DebtorReminderSetting
        self.switch_on()
        self.tick()
        s = DebtorReminderSetting.objects.get()
        self.assertIsNotNone(s.last_run_at)
        self.assertIn("1 emailed", s.last_result)
        self.assertTrue(AuditLog.objects.filter(action="Debtor Reminder", user__isnull=True).exists())

    def test_switching_off_stops_it(self):
        self.switch_on()
        self.client.post(reverse("debtor_reminder_settings"), {"weekday": "0", "min_days_owed": "7"})
        self.assertEqual(self.tick(), [])

    def test_bad_settings_are_refused(self):
        r = self.client.post(reverse("debtor_reminder_settings"), {"enabled": "on", "weekday": "9", "min_days_owed": "x"}, follow=True)
        self.assertContains(r, "Choose a day")
        from sales.models import DebtorReminderSetting
        self.assertFalse(DebtorReminderSetting.objects.exists())

    def test_cashier_cannot_change_the_setting(self):
        from django.test import override_settings
        cashier = add_staff(self.business, "Cashier", "cash7")
        self.client.logout()
        self.client.login(username=cashier.username, password=PASSWORD)
        with override_settings(RBAC_MODE="enforce"):
            self.client.post(reverse("debtor_reminder_settings"), {"enabled": "on", "weekday": "0", "min_days_owed": "7"})
        from sales.models import DebtorReminderSetting
        self.assertFalse(DebtorReminderSetting.objects.exists())
