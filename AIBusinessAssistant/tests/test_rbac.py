import re
from pathlib import Path

from django.contrib.auth.models import User
from django.test import TestCase, override_settings
from django.urls import get_resolver, reverse

from accounts.models import StaffProfile
from accounts.rbac import POLICY, allowed_roles
from inventory.models import Inventory

from .helpers import PASSWORD, make_product, make_tenant


def add_staff(business, role, username, active=True):
    user = User.objects.create_user(username=username, password=PASSWORD)
    StaffProfile.objects.create(staff=user, business=business, role_type=role, is_active=active)
    return user


class PolicyCompletenessTests(TestCase):
    """Every URL name in the business apps must be classified (gated or explicitly open)."""

    OPEN = {"index"}  # none currently needed; add deliberately, never by accident

    def test_every_business_route_is_classified(self):
        names = set()
        for app in ("inventory", "sales", "catalog"):
            text = (Path(__file__).resolve().parents[2] / app / "urls.py").read_text()
            names |= set(re.findall(r"name=['\"]([\w-]+)['\"]", text))
        missing = sorted(n for n in names if n not in POLICY and n not in self.OPEN)
        self.assertEqual(missing, [], f"Unclassified URL names (add to accounts/rbac.py): {missing}")

    def test_policy_names_resolve(self):
        resolver = get_resolver()
        for name in POLICY:
            with self.subTest(name=name):
                self.assertIn(name, resolver.reverse_dict, f"{name} is in POLICY but is not a URL name")


@override_settings(RBAC_MODE="enforce")
class EnforceTests(TestCase):
    def setUp(self):
        self.owner, self.business = make_tenant("alpha")
        self.product = make_product(self.business, "Soap", stock=5)
        self.users = {r: add_staff(self.business, r, r.replace(" ", "").lower())
                      for r in ("Branch Manager", "Sales", "Cashier")}

    def _as(self, role):
        user = self.owner if role == "Admin" else self.users[role]
        self.client.logout()
        self.client.login(username=user.username, password=PASSWORD)

    def test_cashier_can_sell_and_see_stock(self):
        self._as("Cashier")
        for name in ("sales", "view_sales", "customers", "view_inventory"):
            with self.subTest(name=name):
                self.assertEqual(self.client.get(reverse(name)).status_code, 200)

    def test_sidebar_counter_apis_work_for_cashier(self):
        self._as("Cashier")
        self.assertEqual(self.client.get(reverse("low_stock_count_api")).status_code, 200)

    def test_cashier_blocked_from_management_pages(self):
        self._as("Cashier")
        for name in ("inventory", "supplier_list", "category_list", "tax_list", "purchase_list"):
            with self.subTest(name=name):
                response = self.client.get(reverse(name))
                self.assertEqual(response.status_code, 302)
                self.assertEqual(response["Location"], reverse("index"))

    def test_cashier_cannot_delete_product_and_nothing_is_deleted(self):
        self._as("Cashier")
        self.client.post(reverse("delete_inventory", args=[self.product.pk]))
        self.assertTrue(Inventory.objects.filter(pk=self.product.pk).exists())

    def test_cashier_cannot_refund(self):
        self._as("Cashier")
        self.assertEqual(self.client.post(reverse("refund_sale", args=[1])).status_code, 302)

    def test_sales_role_can_edit_customers_but_not_delete(self):
        self.assertIn("Sales", allowed_roles("update_customer"))
        self.assertNotIn("Sales", allowed_roles("delete_customer"))

    def test_manager_and_admin_keep_management_access(self):
        for role in ("Branch Manager", "Admin"):
            self._as(role)
            for name in ("inventory", "supplier_list", "category_list", "tax_list"):
                with self.subTest(role=role, name=name):
                    self.assertEqual(self.client.get(reverse(name)).status_code, 200)

    def test_api_denial_is_json_403(self):
        self._as("Cashier")
        response = self.client.get(reverse("pending_po_count_api"))  # allowed for all
        self.assertEqual(response.status_code, 200)
        response = self.client.get(reverse("generate_sku"), HTTP_X_REQUESTED_WITH="XMLHttpRequest")
        self.assertEqual(response.status_code, 403)
        self.assertIn("error", response.json())

    def test_deactivated_staff_are_locked_out_of_gated_pages(self):
        add_staff(self.business, "Admin", "formeradmin", active=False)
        self.client.login(username="formeradmin", password=PASSWORD)
        self.assertEqual(self.client.get(reverse("inventory")).status_code, 302)
        self.assertEqual(self.client.get(reverse("sales")).status_code, 302)

    def test_superuser_bypasses(self):
        su = User.objects.create_superuser("root", "r@example.com", PASSWORD)
        self.client.login(username="root", password=PASSWORD)
        self.assertNotEqual(self.client.get(reverse("supplier_list")).status_code, 403)


class AuditModeTests(TestCase):
    """Default mode must not change behaviour for anyone."""

    def test_default_mode_is_audit(self):
        from django.conf import settings
        self.assertEqual(settings.RBAC_MODE, "audit")

    def test_audit_mode_allows_but_logs(self):
        owner, business = make_tenant("alpha")
        cashier = add_staff(business, "Cashier", "cashier1")
        self.client.login(username="cashier1", password=PASSWORD)
        with self.assertLogs("rbac", level="WARNING") as logs:
            response = self.client.get(reverse("supplier_list"))
        self.assertEqual(response.status_code, 200)
        self.assertIn("WOULD-DENY", logs.output[0])

    @override_settings(RBAC_MODE="off")
    def test_off_mode_is_silent(self):
        owner, business = make_tenant("alpha")
        add_staff(business, "Cashier", "cashier1")
        self.client.login(username="cashier1", password=PASSWORD)
        self.assertEqual(self.client.get(reverse("supplier_list")).status_code, 200)


@override_settings(RBAC_MODE="enforce")
class EnforcementRehearsalTests(TestCase):
    """A dress rehearsal of switching to enforce: every page that needs no id is opened as every role.
    What the policy allows must open without an error; what it blocks must be refused (and nothing behind it runs)."""

    MUTATING = ("delete", "cancel", "dispatch", "receive", "dispose", "deactivate", "reactivate", "refund", "retry",
                "post_", "test", "logout", "mark_", "reorder", "generate", "print", "select")

    def setUp(self):
        from django.urls import NoReverseMatch
        self.NoReverseMatch = NoReverseMatch
        self.owner, self.business = make_tenant("rehearse")
        make_product(self.business, "Soap", stock=5)
        self.users = {"Admin": self.owner}
        for role in ("Branch Manager", "Sales", "Cashier"):
            self.users[role] = add_staff(self.business, role, role.replace(" ", "").lower())

    def pages(self):
        for name in sorted(POLICY):
            try:
                yield name, reverse(name)
            except self.NoReverseMatch:
                continue

    def test_every_role_gets_exactly_what_the_policy_says(self):
        checked = 0
        for role, user in self.users.items():
            self.client.logout()
            self.client.login(username=user.username, password=PASSWORD)
            for name, url in self.pages():
                allowed = role in POLICY[name]
                if allowed and any(word in name for word in self.MUTATING):
                    continue                                  # allowed but could change data on GET: policy is tested instead
                with self.subTest(role=role, page=name):
                    response = self.client.get(url)
                    if allowed:
                        self.assertNotIn(response.status_code, (403, 500), name)
                        if response.status_code == 302:
                            self.assertNotEqual(response["Location"], reverse("index"), f"{role} was turned away from {name}")
                    else:
                        self.assertIn(response.status_code, (302, 403), name)
                checked += 1
        self.assertGreater(checked, 150)
