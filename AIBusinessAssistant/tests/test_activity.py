from django.test import TestCase
from django.urls import reverse

from accounts.models import AuditLog

from .helpers import PASSWORD, make_tenant
from .test_rbac import add_staff


class ActivityLogTests(TestCase):
    def setUp(self):
        self.alpha, self.alpha_biz = make_tenant("alpha")
        self.beta, _ = make_tenant("beta")
        self.cashier = add_staff(self.alpha_biz, "Cashier", "alphacashier")

    def test_sign_in_sign_out_and_failed_attempt_are_recorded(self):
        self.client.post(reverse("user-login"), {"username": self.alpha.username, "password": "wrong-password"})
        self.client.login(username=self.alpha.username, password=PASSWORD)
        self.client.logout()
        actions = set(AuditLog.objects.filter(user=self.alpha).values_list("action", flat=True))
        self.assertTrue({"Login Failed", "Login", "Logout"} <= actions, actions)
        self.assertFalse(AuditLog.objects.filter(description__icontains="wrong-password").exists())

    def test_admin_sees_only_their_own_business(self):
        AuditLog.objects.create(user=self.alpha, action="Sale Completed", description="alpha sale")
        AuditLog.objects.create(user=self.beta, action="Sale Completed", description="beta secret sale")
        self.client.login(username=self.alpha.username, password=PASSWORD)
        r = self.client.get(reverse("activity_log"))
        self.assertContains(r, "alpha sale")
        self.assertNotContains(r, "beta secret sale")

    def test_search_and_filter(self):
        AuditLog.objects.create(user=self.alpha, action="Sale Refunded", description="refund one")
        AuditLog.objects.create(user=self.alpha, action="Sale Completed", description="sale two")
        self.client.login(username=self.alpha.username, password=PASSWORD)
        r = self.client.get(reverse("activity_log"), {"action": "Sale Refunded"})
        self.assertContains(r, "refund one")
        self.assertNotContains(r, "sale two")
        r = self.client.get(reverse("activity_log"), {"q": "sale two"})
        self.assertContains(r, "sale two")

    def test_cashier_is_refused(self):
        self.client.login(username="alphacashier", password=PASSWORD)
        self.assertIn(self.client.get(reverse("activity_log")).status_code, (302, 403))


class PosQueryCountTests(TestCase):
    def test_product_page_query_count_does_not_grow_with_products(self):
        from django.db import connection
        from django.test.utils import CaptureQueriesContext

        from inventory.models import Category

        from .helpers import make_product
        owner, biz = make_tenant("qc")
        self.client.login(username=owner.username, password=PASSWORD)

        def count():
            with CaptureQueriesContext(connection) as ctx:
                self.client.get(reverse("sales"))
            return len(ctx)

        for i in range(2):
            make_product(biz, f"P{i}")
        few = count()
        for i in range(10):
            p = make_product(biz, f"Q{i}")
            p.category = Category.objects.create(business=biz, name=f"C{i}")
            p.save()
        self.assertLessEqual(count(), few + 2)


class CategoryListQueryCountTests(TestCase):
    def test_category_list_query_count_is_flat(self):
        from django.db import connection
        from django.test.utils import CaptureQueriesContext

        from inventory.models import Category

        owner, biz = make_tenant("cq")
        self.client.login(username=owner.username, password=PASSWORD)

        def count():
            with CaptureQueriesContext(connection) as ctx:
                self.client.get(reverse("category_list"))
            return len(ctx)

        Category.objects.create(business=biz, name="One")
        few = count()
        for i in range(10):
            Category.objects.create(business=biz, name=f"More{i}")
        self.assertLessEqual(count(), few + 1)
        self.assertContains(self.client.get(reverse("category_list")), "More3")


class ActivityCsvTests(TestCase):
    def setUp(self):
        self.alpha, self.biz = make_tenant("csva")
        self.beta, _ = make_tenant("csvb")
        self.cashier = add_staff(self.biz, "Cashier", "csvcashier")

    def test_export_is_filtered_isolated_and_formula_safe(self):
        AuditLog.objects.create(user=self.alpha, action="Login Failed", description='Failed sign-in for "=HYPERLINK(1)"')
        AuditLog.objects.create(user=self.alpha, action="Sale Completed", description="alpha sale")
        AuditLog.objects.create(user=self.beta, action="Sale Completed", description="beta secret")
        self.client.login(username=self.alpha.username, password=PASSWORD)
        r = self.client.get(reverse("activity_log_csv"))
        body = r.content.decode()
        self.assertEqual(r["Content-Type"].split(";")[0], "text/csv")
        self.assertIn("alpha sale", body)
        self.assertNotIn("beta secret", body)
        r = self.client.get(reverse("activity_log_csv"), {"q": "HYPERLINK"})
        import csv, io
        rows = list(csv.reader(io.StringIO(r.content.decode())))
        self.assertEqual(len(rows), 2)
        self.assertFalse(any(c.startswith("=") for row in rows for c in row))
        self.assertTrue(AuditLog.objects.filter(action="Export", user=self.alpha).exists())

    def test_cashier_cannot_export(self):
        self.client.login(username="csvcashier", password=PASSWORD)
        self.assertEqual(self.client.get(reverse("activity_log_csv")).status_code, 403)


class ActivityDateRangeTests(TestCase):
    def test_date_range_filters_page_and_csv_and_ignores_bad_dates(self):
        import datetime

        from django.db import models
        from django.utils import timezone
        owner, _ = make_tenant("dr")
        old = AuditLog.objects.create(user=owner, action="Sale Completed", description="old entry")
        # the log refuses edits, so age the row through the base queryset (test set-up only)
        models.QuerySet.update(AuditLog.objects.filter(pk=old.pk), created_at=timezone.now() - datetime.timedelta(days=30))
        AuditLog.objects.create(user=owner, action="Sale Completed", description="fresh entry")
        self.client.login(username=owner.username, password=PASSWORD)
        today = timezone.localdate().isoformat()
        r = self.client.get(reverse("activity_log"), {"from": today})
        self.assertContains(r, "fresh entry")
        self.assertNotContains(r, "old entry")
        r = self.client.get(reverse("activity_log_csv"), {"to": (timezone.localdate() - datetime.timedelta(days=10)).isoformat()})
        self.assertIn("old entry", r.content.decode())
        self.assertNotIn("fresh entry", r.content.decode())
        self.assertEqual(self.client.get(reverse("activity_log"), {"from": "garbage"}).status_code, 200)


class RbacDenialLoggingTests(TestCase):
    def setUp(self):
        self.owner, self.biz = make_tenant("rbl")
        self.cashier = add_staff(self.biz, "Cashier", "rblcashier")

    def denials(self):
        return AuditLog.objects.filter(user=self.cashier, action__in=("Access Denied", "Access Would Be Denied"))

    def test_audit_mode_lets_the_request_through_but_records_it_once(self):
        from django.test import override_settings
        self.client.login(username="rblcashier", password=PASSWORD)
        with override_settings(RBAC_MODE="audit"):
            first = self.client.get(reverse("register_staff"))
            self.client.get(reverse("register_staff"))
        self.assertEqual(first.status_code, 200)                      # nothing is blocked in audit mode
        rows = self.denials()
        self.assertEqual(rows.count(), 1)                             # repeats within 10 minutes are not logged again
        self.assertEqual(rows.first().action, "Access Would Be Denied")
        self.assertIn("Cashier", rows.first().description)
        self.assertIn("register_staff", rows.first().description)

    def test_enforce_mode_blocks_and_records(self):
        from django.test import override_settings
        self.client.login(username="rblcashier", password=PASSWORD)
        with override_settings(RBAC_MODE="enforce"):
            r = self.client.get(reverse("register_staff"))
        self.assertEqual(r.status_code, 302)
        self.assertEqual(self.denials().first().action, "Access Denied")

    def test_allowed_pages_record_nothing_and_the_manager_sees_the_entries(self):
        from django.test import override_settings
        self.client.login(username="rblcashier", password=PASSWORD)
        with override_settings(RBAC_MODE="audit"):
            self.client.get(reverse("view_inventory"))
            self.client.get(reverse("register_staff"))
        self.assertEqual(self.denials().count(), 1)
        self.client.logout()
        self.client.login(username=self.owner.username, password=PASSWORD)
        self.assertContains(self.client.get(reverse("activity_log")), "tried register_staff")

    def test_rbac_report_command_runs(self):
        from io import StringIO

        from django.core.management import call_command
        AuditLog.objects.create(user=self.cashier, action="Access Would Be Denied", description="x (Cashier) tried register_staff [GET]")
        out = StringIO()
        call_command("rbac_report", stdout=out)
        text = out.getvalue()
        self.assertIn("Cashier:", text)
        self.assertIn("1 x x (Cashier) tried register_staff", text)
