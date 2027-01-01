"""Role-aware sidebar, dashboard visibility, and admin-only account routes."""
from django.test import TestCase, override_settings
from django.urls import reverse

from accounts.models import StaffProfile
from sales.models import Sale

from .helpers import PASSWORD, make_tenant
from .test_rbac import add_staff


def sidebar_links(html):
    return html


class SidebarTests(TestCase):
    def setUp(self):
        self.owner, self.business = make_tenant("alpha")
        add_staff(self.business, "Cashier", "till1")
        add_staff(self.business, "Branch Manager", "mgr1")

    def _page(self, username):
        self.client.logout()
        self.client.login(username=username, password=PASSWORD)
        return self.client.get(reverse("view_inventory")).content.decode()

    @override_settings(RBAC_MODE="enforce")
    def test_cashier_sidebar_hides_management_links(self):
        html = self._page("till1")
        for hidden in ("supplier_list", "purchase_list", "tax_list", "discount_list", "category_list",
                       "warehouse_list", "staff_list", "inventory_history"):
            self.assertNotIn(reverse(hidden), html, hidden)
        for shown in ("sales", "customers", "view_inventory", "view_sales"):
            self.assertIn(reverse(shown), html, shown)

    @override_settings(RBAC_MODE="enforce")
    def test_manager_sees_management_but_not_staff_registration(self):
        html = self._page("mgr1")
        self.assertIn(reverse("supplier_list"), html)
        self.assertIn(reverse("staff_list"), html)
        self.assertNotIn(reverse("register_staff"), html)

    @override_settings(RBAC_MODE="enforce")
    def test_admin_sees_everything(self):
        html = self._page(self.owner.username)
        for name in ("supplier_list", "purchase_list", "tax_list", "register_staff", "staff_list", "warehouse_list"):
            self.assertIn(reverse(name), html, name)

    def test_audit_mode_changes_nothing_in_the_sidebar(self):
        html = self._page("till1")
        for name in ("supplier_list", "purchase_list", "tax_list", "register_staff"):
            self.assertIn(reverse(name), html, name)


class DashboardVisibilityTests(TestCase):
    def setUp(self):
        self.owner, self.business = make_tenant("alpha")
        add_staff(self.business, "Cashier", "till1")

    def _login(self, username):
        self.client.logout()
        self.client.login(username=username, password=PASSWORD)

    @override_settings(RBAC_MODE="enforce")
    def test_cashier_cannot_use_profit_or_ai_insight_endpoints(self):
        self._login("till1")
        for name in ("profit-analytics", "ai-insights"):
            with self.subTest(name=name):
                self.assertEqual(self.client.get(reverse(name)).status_code, 403)

    @override_settings(RBAC_MODE="enforce")
    def test_cashier_may_open_the_chat_but_only_gets_the_limited_answers(self):
        self._login("till1")
        self.assertEqual(self.client.get(reverse("ai-chat-history")).status_code, 200)
        reply = self.client.post(reverse("ai-chat"), {"message": "what are my sales today"}, content_type="application/json")
        self.assertEqual(reply.status_code, 200)
        self.assertIn("only available to managers", reply.json()["reply"])

    @override_settings(RBAC_MODE="enforce")
    def test_cashier_dashboard_hides_profit_cards_and_redacts_profit(self):
        self._login("till1")
        html = self.client.get(reverse("index")).content.decode()
        self.assertIn('class="db-kpi success" style="display:none" hidden', html)
        self.assertNotIn('<section class="db-chat" aria-labelledby="assistantTitle" style="display:none" hidden', html)
        self.assertNotIn("Cash flow advice", html)
        self.assertEqual(self.client.get(reverse("dashboard-api")).json()["total_profit"], 0)

    @override_settings(RBAC_MODE="enforce")
    def test_admin_dashboard_keeps_profit(self):
        self._login(self.owner.username)
        html = self.client.get(reverse("index")).content.decode()
        self.assertNotIn('class="db-kpi success" style="display:none"', html)
        self.assertNotIn('assistantTitle" style="display:none"', html)
        self.assertEqual(self.client.get(reverse("profit-analytics")).status_code, 200)

    def test_audit_mode_keeps_everything_visible(self):
        self._login("till1")
        html = self.client.get(reverse("index")).content.decode()
        self.assertNotIn('style="display:none" hidden', html.split("db-kpi-grid")[1][:900])
        self.assertEqual(self.client.get(reverse("profit-analytics")).status_code, 200)


@override_settings(RBAC_MODE="enforce")
class AccountEscalationTests(TestCase):
    """register_staff previously had no role check: a Cashier could mint an Admin."""

    def setUp(self):
        self.owner, self.business = make_tenant("alpha")
        add_staff(self.business, "Cashier", "till1")
        add_staff(self.business, "Branch Manager", "mgr1")

    def _payload(self):
        return {"username": "sneaky", "password1": "Xk29-long-pass!", "password2": "Xk29-long-pass!",
                "role_type": "Admin", "email": "s@example.com"}

    def test_cashier_cannot_register_staff(self):
        self.client.login(username="till1", password=PASSWORD)
        response = self.client.post(reverse("register_staff"), self._payload())
        self.assertEqual(response.status_code, 302)
        self.assertFalse(StaffProfile.objects.filter(staff__username="sneaky").exists())

    def test_manager_cannot_register_staff_but_can_list(self):
        self.client.login(username="mgr1", password=PASSWORD)
        self.assertEqual(self.client.get(reverse("register_staff")).status_code, 302)
        self.assertEqual(self.client.get(reverse("staff_list")).status_code, 200)

    def test_cashier_cannot_list_staff_or_edit_business(self):
        self.client.login(username="till1", password=PASSWORD)
        self.assertEqual(self.client.get(reverse("staff_list")).status_code, 302)
        self.assertEqual(self.client.get(reverse("business_profile")).status_code, 302)

    def test_admin_can_open_registration(self):
        self.client.login(username=self.owner.username, password=PASSWORD)
        self.assertEqual(self.client.get(reverse("register_staff")).status_code, 200)

    def test_cashier_keeps_own_profile_and_password_pages(self):
        self.client.login(username="till1", password=PASSWORD)
        self.assertEqual(self.client.get(reverse("staff_profile")).status_code, 200)
        self.assertEqual(self.client.get(reverse("change_password")).status_code, 200)


class DashboardChatVisibilityTests(TestCase):
    def test_cashier_sees_the_chat_but_not_money_prompts_when_enforced(self):



        owner, biz = make_tenant("chv")
        add_staff(biz, "Cashier", "chvcash")
        self.client.login(username="chvcash", password=PASSWORD)
        with override_settings(RBAC_MODE="enforce"):
            html = self.client.get(reverse("index")).content.decode()
        self.assertNotIn('aria-labelledby="assistantTitle" style="display:none"', html)
        self.assertIn("How to sell", html)
        self.assertNotIn("Cash flow advice", html)
