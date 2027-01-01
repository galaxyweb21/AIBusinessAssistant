"""Daily/weekly summary emails and the background job queue."""
import datetime
from decimal import Decimal
from unittest import mock

from django.core import mail
from django.test import TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from accounts import digest, jobs
from accounts.models import AuditLog, BackgroundJob, EmailSummary
from sales.models import Sale, SaleItem

from .helpers import PASSWORD, make_product, make_tenant
from .test_rbac import add_staff


def at(hour, minute=0, day=None):
    day = day or timezone.localdate()
    return timezone.make_aware(datetime.datetime.combine(day, datetime.time(hour, minute)))


class Base(TestCase):
    def setUp(self):
        self.user, self.business = make_tenant("mail")
        self.user.email = "owner@example.com"
        self.user.save()
        self.soap = make_product(self.business, "Soap", stock=50, cost="2.00", price="10.00")
        self.client.login(username=self.user.username, password=PASSWORD)
        self.settings = EmailSummary.objects.create(business=self.business, frequency="daily")

    def sell(self, qty=2):
        self.client.post(reverse("sales"), {"payment_method": "Cash", "amount_paid": "100", "sale_type": "Completed",
                                            "product_id": [str(self.soap.pk)], "quantity": [str(qty)]})


class SchedulingTests(Base):
    def test_nothing_before_the_send_time_then_one_job_per_day(self):
        self.assertEqual(digest.enqueue_due(at(19, 59)), 0)
        self.assertEqual(digest.enqueue_due(at(20, 0)), 1)
        self.assertEqual(digest.enqueue_due(at(23, 30)), 0)                     # same day: no second job
        self.assertEqual(BackgroundJob.objects.count(), 1)
        self.assertEqual(digest.enqueue_due(at(20, 5, timezone.localdate() + datetime.timedelta(days=1))), 1)

    def test_off_means_off_and_weekly_waits_for_its_day(self):
        self.settings.frequency = "off"
        self.settings.save()
        self.assertEqual(digest.enqueue_due(at(21)), 0)
        self.settings.frequency = "weekly"
        self.settings.save()
        day = timezone.localdate()
        monday = day - datetime.timedelta(days=day.weekday())
        self.assertEqual(digest.enqueue_due(at(21, day=monday + datetime.timedelta(days=1))), 0)
        self.assertEqual(digest.enqueue_due(at(21, day=monday)), 1)

    def test_businesses_are_independent(self):
        other_user, other = make_tenant("other")
        EmailSummary.objects.create(business=other, frequency="daily")
        self.assertEqual(digest.enqueue_due(at(21)), 2)


class SendingTests(Base):
    def test_the_email_has_the_days_numbers_and_goes_to_owner_admins_and_extras(self):
        self.sell(3)
        admin = add_staff(self.business, "Admin", "adm2")
        admin.email = "admin2@example.com"
        admin.save()
        cashier = add_staff(self.business, "Cashier", "csh")
        cashier.email = "cashier@example.com"
        cashier.save()
        self.settings.extra_recipients = "accountant@example.com"
        self.settings.save()
        digest.enqueue_due(at(21))
        jobs.run_one()
        self.assertEqual(len(mail.outbox), 1)
        msg = mail.outbox[0]
        self.assertEqual(sorted(msg.to), ["accountant@example.com", "admin2@example.com", "owner@example.com"])
        self.assertNotIn("cashier@example.com", msg.to)
        self.assertIn("Total takings: 30.00", msg.body)
        self.assertIn("Soap: 3 sold", msg.body)
        self.assertIn("30.00", msg.alternatives[0][0])
        job = BackgroundJob.objects.get()
        self.assertEqual(job.status, "done")
        self.assertIsNotNone(EmailSummary.objects.get().last_sent_at)

    def test_business_name_is_escaped_in_the_html_part(self):
        self.business.name = "<script>x</script> Shop"
        self.business.save()
        subject, text, html = digest.render(self.business, "daily", timezone.localdate())
        self.assertNotIn("<script>x", html)

    def test_no_address_is_a_calm_skip_not_a_retry_loop(self):
        self.user.email = ""
        self.user.save()
        digest.enqueue_due(at(21))
        jobs.run_one()
        job = BackgroundJob.objects.get()
        self.assertEqual((job.status, job.attempts), ("done", 1))
        self.assertIn("No email address", job.result)
        self.assertEqual(mail.outbox, [])

    def test_switching_off_before_the_job_runs_cancels_it(self):
        digest.enqueue_due(at(21))
        self.settings.frequency = "off"
        self.settings.save()
        jobs.run_one()
        self.assertEqual(mail.outbox, [])
        self.assertEqual(BackgroundJob.objects.get().status, "done")


class QueueTests(Base):
    def test_a_failing_send_is_retried_later_and_succeeds(self):
        digest.enqueue_due(at(21))
        with mock.patch.object(digest, "send", side_effect=OSError("smtp down")):
            job = jobs.run_one()
        self.assertEqual((job.status, job.attempts), ("pending", 1))
        self.assertIn("smtp down", job.last_error)
        self.assertGreater(job.run_after, timezone.now() + datetime.timedelta(minutes=4))
        self.assertIsNone(jobs.run_one())                                       # not due yet
        BackgroundJob.objects.update(run_after=timezone.now())
        job = jobs.run_one()
        self.assertEqual((job.status, job.last_error), ("done", ""))
        self.assertEqual(len(mail.outbox), 1)

    def test_it_gives_up_after_five_tries_and_can_be_retried_by_hand(self):
        digest.enqueue_due(at(21))
        with mock.patch.object(digest, "send", side_effect=OSError("down")):
            for _ in range(jobs.MAX_ATTEMPTS):
                BackgroundJob.objects.update(run_after=timezone.now())
                job = jobs.run_one()
        self.assertEqual((job.status, job.attempts), ("failed", jobs.MAX_ATTEMPTS))
        self.assertIsNone(jobs.run_one())
        self.client.post(reverse("job_retry", args=[job.pk]))
        job.refresh_from_db()
        self.assertEqual((job.status, job.attempts), ("pending", 0))
        jobs.run_one()
        self.assertEqual(len(mail.outbox), 1)

    def test_a_job_stuck_running_after_a_crash_is_picked_up_again(self):
        job, _ = jobs.enqueue("k1", "digest", self.business, {"frequency": "daily", "day": timezone.localdate().isoformat()})
        BackgroundJob.objects.filter(pk=job.pk).update(status="running", started_at=timezone.now() - datetime.timedelta(minutes=30))
        self.assertIsNotNone(jobs.run_one())
        self.assertEqual(BackgroundJob.objects.get(pk=job.pk).status, "done")

    def test_a_job_claimed_by_someone_else_is_not_run_twice(self):
        job, _ = jobs.enqueue("k2", "digest", self.business, {"frequency": "daily", "day": timezone.localdate().isoformat()})
        BackgroundJob.objects.filter(pk=job.pk).update(status="running", started_at=timezone.now())
        self.assertIsNone(jobs.run_one())

    def test_unknown_kind_fails_without_stopping_the_queue(self):
        jobs.enqueue("k3", "mystery")
        job, _ = jobs.enqueue("k4", "digest", self.business, {"frequency": "daily", "day": timezone.localdate().isoformat()})
        self.assertEqual(jobs.run_due(), 2)
        self.assertEqual(BackgroundJob.objects.get(key="k3").status, "failed")
        self.assertEqual(BackgroundJob.objects.get(key="k4").status, "done")

    def test_same_key_never_creates_two_jobs(self):
        jobs.enqueue("same", "digest")
        _, created = jobs.enqueue("same", "digest")
        self.assertFalse(created)

    def test_run_jobs_command_does_one_pass(self):
        from django.core.management import call_command
        with override_settings(DIGEST_SEND_TIME="00:00"):
            call_command("run_jobs", stdout=mock.MagicMock())
        self.assertEqual(len(mail.outbox), 1)


class PageTests(Base):
    def test_save_validates_and_logs(self):
        bad = self.client.post(reverse("email_summaries"), {"frequency": "weekly", "extra_recipients": "not-an-email"}, follow=True)
        self.assertContains(bad, "do not look like email addresses")
        self.assertEqual(EmailSummary.objects.get().frequency, "daily")
        self.client.post(reverse("email_summaries"), {"frequency": "weekly", "extra_recipients": "a@x.com; b@x.com, a@x.com"})
        s = EmailSummary.objects.get()
        self.assertEqual((s.frequency, s.extra_recipients), ("weekly", "a@x.com, b@x.com"))
        self.assertTrue(AuditLog.objects.filter(action="Email Summary Settings").exists())
        self.client.post(reverse("email_summaries"), {"frequency": "bogus"})
        self.assertEqual(EmailSummary.objects.get().frequency, "off")

    def test_test_button_sends_even_when_summaries_are_off(self):
        self.settings.frequency = "off"
        self.settings.save()
        self.client.post(reverse("email_summary_test"))
        self.assertEqual(len(mail.outbox), 1)

    def test_admin_only_and_retry_is_tenant_scoped(self):
        add_staff(self.business, "Cashier", "c9")
        c = self.__class__.client_class()
        c.login(username="c9", password=PASSWORD)
        with override_settings(RBAC_MODE="enforce"):
            self.assertEqual(c.get(reverse("email_summaries")).status_code, 302)
        other_user, other = make_tenant("zz")
        job, _ = jobs.enqueue("foreign", "digest", other)
        BackgroundJob.objects.filter(pk=job.pk).update(status="failed")
        self.assertEqual(self.client.post(reverse("job_retry", args=[job.pk])).status_code, 404)
        self.assertEqual(self.client.get(reverse("email_summaries")).status_code, 200)
