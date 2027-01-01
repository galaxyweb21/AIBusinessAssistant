"""Authentication requirements, cross-tenant isolation, and AI chat guards."""
from unittest import mock

from django.core.cache import cache
from django.test import TestCase
from django.urls import reverse

from catalog.models import Category
from dashboard.models import AIChatHistory
from inventory.models import Inventory
from sales.models import Customer

from .helpers import PASSWORD, make_customer, make_product, make_tenant


class AnonymousAccessTests(TestCase):
    """Every business page/API must refuse anonymous users."""

    PROTECTED = [
        "index", "dashboard-api", "sales-chart", "top-products", "ai-insights",
        "profit-analytics", "ai-chat-history", "business-alerts", "inventory-modal",
        "sales", "view_sales", "customers", "tax_list", "discount_list",
        "inventory", "view_inventory", "inventory_history", "supplier_list",
        "purchase_list", "category_list",
    ]

    def test_protected_urls_do_not_serve_anonymous_users(self):
        for name in self.PROTECTED:
            with self.subTest(name=name):
                response = self.client.get(reverse(name))
                self.assertIn(response.status_code, (301, 302, 401, 403), f"{name} -> {response.status_code}")
                if response.status_code in (301, 302):
                    self.assertIn("/", response["Location"])
                    self.assertNotIn("dashboard", response["Location"].lower().replace("login", ""))

    def test_ai_chat_requires_auth(self):
        response = self.client.post(reverse("ai-chat"), {"message": "hi"}, content_type="application/json")
        self.assertIn(response.status_code, (401, 403))


class TenantIsolationTests(TestCase):
    def setUp(self):
        self.user_a, self.biz_a = make_tenant("alpha")
        self.user_b, self.biz_b = make_tenant("beta")
        self.product_a = make_product(self.biz_a, "Alpha-only item", stock=0)
        self.product_b = make_product(self.biz_b, "Beta-only item", stock=0)
        self.client.login(username=self.user_a.username, password=PASSWORD)

    def test_inventory_modal_api_only_lists_own_business(self):
        response = self.client.get(reverse("inventory-modal"), {"type": "out"})
        self.assertEqual(response.status_code, 200)
        names = [row["product_name"] for row in response.json()]
        self.assertIn("Alpha-only item", names)
        self.assertNotIn("Beta-only item", names)

    def test_cannot_delete_other_tenants_product(self):
        self.client.post(reverse("delete_inventory", args=[self.product_b.pk]))
        self.assertTrue(Inventory.objects.filter(pk=self.product_b.pk).exists())

    def test_cannot_view_update_form_of_other_tenants_product(self):
        response = self.client.get(reverse("update_inventory", args=[self.product_b.pk]))
        self.assertEqual(response.status_code, 404)

    def test_cannot_delete_other_tenants_customer(self):
        customer_b = make_customer(self.biz_b, "Kofi")
        response = self.client.post(reverse("delete_customer", args=[customer_b.pk]))
        self.assertEqual(response.status_code, 404)
        self.assertTrue(Customer.objects.filter(pk=customer_b.pk).exists())

    def test_cannot_read_other_tenants_sale_detail(self):
        from sales.models import Sale
        sale_b = Sale.objects.create(business=self.biz_b, total=10)
        response = self.client.get(reverse("sale-detail-api", args=[sale_b.pk]))
        self.assertEqual(response.status_code, 404)

    def test_cannot_edit_or_delete_other_tenants_category(self):
        category_b = Category.objects.create(business=self.biz_b, name="Secret")
        self.assertEqual(self.client.get(reverse("edit_category", args=[category_b.pk])).status_code, 404)
        self.client.post(reverse("delete_category", args=[category_b.pk]))
        self.assertTrue(Category.objects.filter(pk=category_b.pk).exists())

    def test_ai_chat_history_is_scoped_to_user_and_business(self):
        AIChatHistory.objects.create(business=self.biz_a, user=self.user_a, user_message="mine", ai_response="ok")
        AIChatHistory.objects.create(business=self.biz_b, user=self.user_b, user_message="theirs", ai_response="ok")
        response = self.client.get(reverse("ai-chat-history"))
        self.assertEqual(response.status_code, 200)
        body = response.content.decode()
        self.assertIn("mine", body)
        self.assertNotIn("theirs", body)

    def test_clearing_chat_history_does_not_touch_other_tenants(self):
        AIChatHistory.objects.create(business=self.biz_a, user=self.user_a, user_message="mine", ai_response="ok")
        other = AIChatHistory.objects.create(business=self.biz_b, user=self.user_b, user_message="theirs", ai_response="ok")
        self.client.delete(reverse("ai-chat-history"))
        self.assertTrue(AIChatHistory.objects.filter(pk=other.pk).exists())
        self.assertFalse(AIChatHistory.objects.filter(business=self.biz_a).exists())


class AIChatEndpointTests(TestCase):
    def setUp(self):
        cache.clear()
        self.user, self.business = make_tenant("alpha")
        self.client.login(username=self.user.username, password=PASSWORD)
        self.url = reverse("ai-chat")

    def _post(self, message):
        return self.client.post(self.url, {"message": message}, content_type="application/json")

    def test_empty_message_rejected(self):
        self.assertEqual(self._post("   ").status_code, 400)

    def test_oversized_message_rejected(self):
        self.assertEqual(self._post("x" * 4001).status_code, 400)

    def test_non_string_message_rejected(self):
        response = self.client.post(self.url, {"message": ["a"]}, content_type="application/json")
        self.assertEqual(response.status_code, 400)

    @mock.patch("dashboard.views.analyze_with_ai", return_value="Stock is healthy.")
    def test_success_returns_reply_for_own_business(self, analyze):
        response = self._post("How is stock?")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json(), {"reply": "Stock is healthy.", "source": "ai"})   # plain provider text
        self.assertEqual(analyze.call_args.kwargs["business"], self.business)

    @mock.patch("dashboard.views.analyze_with_ai", side_effect=RuntimeError("provider exploded: secret-token"))
    def test_provider_errors_do_not_leak_details(self, _analyze):
        response = self._post("hello")
        self.assertEqual(response.status_code, 500)
        self.assertNotIn("secret-token", response.content.decode())

    @mock.patch("dashboard.views.analyze_with_ai", return_value="ok")
    def test_rate_limited_after_burst(self, _analyze):
        statuses = [self._post("hi").status_code for _ in range(31)]
        self.assertEqual(statuses[:30], [200] * 30)
        self.assertEqual(statuses[30], 429)
