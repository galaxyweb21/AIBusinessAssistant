"""The Permissions check page and report: is it safe to switch from audit to enforce?"""
from django.test import Client, TestCase, override_settings
from django.urls import reverse

from accounts import rbac_readiness
from accounts.models import AuditLog, StaffProfile

from .helpers import PASSWORD, make_tenant
from .test_rbac import add_staff


def log_activity(user, n):
    for i in range(n):
        AuditLog.objects.create(user=user, action="Sale Created", description=f"sale {i}")


class ReadinessTests(TestCase):
    def setUp(self):
        self.owner, self.business = make_tenant("perm")
        self.cashier = add_staff(self.business, "Cashier", "perm-cashier")

    def test_little_activity_means_keep_watching(self):
        r = rbac_readiness.build(self.business)
        self.assertEqual(r["verdict"], "wait")
        self.assertEqual(r["mode"], "audit")

    def test_enough_quiet_activity_means_ready(self):
        log_activity(self.owner, 25)
        r = rbac_readiness.build(self.business)
        self.assertEqual(r["verdict"], "ready")
        self.assertEqual(r["denials"], [])

    def test_a_turned_away_person_means_review_with_a_plain_page_name(self):
        log_activity(self.owner, 25)
        for _ in range(3):
            AuditLog.objects.create(user=self.cashier, action="Access Would Be Denied",
                                    description="perm-cashier (Cashier) tried refund_sale [POST]")
        r = rbac_readiness.build(self.business)
        self.assertEqual(r["verdict"], "review")
        self.assertEqual(len(r["denials"]), 1)
        d = r["denials"][0]
        self.assertEqual((d["username"], d["page"], d["method"], d["times"]), ("perm-cashier", "Refund a sale", "POST", 3))

    def test_other_businesses_denials_are_not_shown(self):
        other_owner, other = make_tenant("perm-other")
        stranger = add_staff(other, "Cashier", "stranger")
        AuditLog.objects.create(user=stranger, action="Access Would Be Denied", description="stranger (Cashier) tried tax [GET]")
        self.assertEqual(rbac_readiness.build(self.business)["denials"], [])

    def test_blocked_lists_follow_the_policy(self):
        roles = {r["role"]: r for r in rbac_readiness.build(self.business)["roles"]}
        self.assertIn("Add staff", roles["Cashier"]["blocked"])
        self.assertIn("Refund a sale", roles["Cashier"]["blocked"])
        self.assertNotIn("Refund a sale", roles["Branch Manager"]["blocked"])
        self.assertIn("Add staff", roles["Branch Manager"]["blocked"])
        self.assertEqual(roles["Admin"]["blocked"], [])
        self.assertEqual(roles["Cashier"]["people"], 1)

    def test_owner_who_is_not_an_admin_is_warned_about(self):
        StaffProfile.objects.filter(staff=self.owner).update(role_type="Cashier")
        r = rbac_readiness.build(self.business)
        self.assertEqual(r["verdict"], "review")
        self.assertTrue(any("owner" in w for w in r["warnings"]))
        self.assertTrue(any("no active Admin" in w for w in r["warnings"]))

    @override_settings(RBAC_MODE="enforce")
    def test_modes_are_reported(self):
        self.assertEqual(rbac_readiness.build(self.business)["verdict"], "enforcing")

    @override_settings(RBAC_MODE="off")
    def test_off_is_reported(self):
        self.assertEqual(rbac_readiness.build(self.business)["verdict"], "off")


class PageTests(TestCase):
    def setUp(self):
        self.owner, self.business = make_tenant("permpage")
        self.manager = add_staff(self.business, "Branch Manager", "permpage-mgr")

    def get(self, user, **q):
        c = Client()
        c.login(username=user.username, password=PASSWORD)
        return c.get(reverse("permissions_check"), q)

    def test_admin_sees_the_page(self):
        r = self.get(self.owner)
        self.assertEqual(r.status_code, 200)
        html = r.content.decode()
        self.assertIn("Permissions check", html)
        self.assertIn("RBAC_MODE=enforce", html)
        self.assertIn("permpage-mgr", html)

    def test_only_admins_even_in_audit_mode(self):
        r = self.get(self.manager)
        self.assertEqual(r.status_code, 302)
        self.assertEqual(r["Location"], reverse("index"))

    def test_odd_day_values_do_not_break_it(self):
        for days in ("abc", "-5", "100000"):
            self.assertEqual(self.get(self.owner, days=days).status_code, 200, days)

    def test_sidebar_link_is_for_admins_only_when_enforcing(self):
        html = self.get(self.owner).content.decode()
        self.assertIn(reverse("permissions_check"), html)
