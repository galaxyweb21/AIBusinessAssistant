import json

from django.db import IntegrityError, transaction
from django.test import TestCase
from django.urls import reverse

from inventory.models import ProductAlias

from .helpers import PASSWORD, make_product, make_tenant


class ProductAliasTests(TestCase):
    def setUp(self):
        self.owner, self.business = make_tenant("nick")
        self.soap = make_product(self.business, "Blue Soap")
        self.water = make_product(self.business, "Water")
        self.client.login(username=self.owner.username, password=PASSWORD)

    def add(self, product, alias):
        return self.client.post(reverse("product_aliases"), {"product": product.pk, "alias": alias}, follow=True)

    def test_add_list_and_delete(self):
        response = self.add(self.soap, "  The   Blue One ")
        self.assertContains(response, "now means Blue Soap")
        alias = ProductAlias.objects.get()
        self.assertEqual((alias.alias, alias.alias_key), ("The Blue One", "the blue one"))
        self.assertContains(self.client.get(reverse("product_aliases")), "The Blue One")
        deleted = self.client.post(reverse("delete_product_alias", args=[alias.pk]), follow=True)
        self.assertContains(deleted, "removed")
        self.assertEqual(ProductAlias.objects.count(), 0)

    def test_delete_requires_post(self):
        alias = ProductAlias.objects.create(business=self.business, product=self.soap, alias="bluey")
        self.assertEqual(self.client.get(reverse("delete_product_alias", args=[alias.pk])).status_code, 405)

    def test_validation_rules(self):
        self.assertContains(self.add(self.soap, "x"), "at least 2 letters")
        self.assertContains(self.add(self.soap, "blue soap"), "already the product")
        self.assertContains(self.add(self.soap, "WATER"), "name of another product")
        self.add(self.soap, "bluey")
        self.assertContains(self.add(self.water, "Bluey"), "already a nickname for Blue Soap")
        for i in range(ProductAlias.MAX_PER_PRODUCT):
            self.add(self.water, f"agua {i}")
        self.assertContains(self.add(self.water, "one too many"), "at most")

    def test_database_enforces_uniqueness_per_business(self):
        ProductAlias.objects.create(business=self.business, product=self.soap, alias="Bluey")
        with self.assertRaises(IntegrityError), transaction.atomic():
            ProductAlias.objects.create(business=self.business, product=self.water, alias="bluey!")

    def test_tenants_are_isolated(self):
        other_owner, other = make_tenant("rival")
        theirs = make_product(other, "Their Soap")
        ProductAlias.objects.create(business=other, product=theirs, alias="secret name")
        page = self.client.get(reverse("product_aliases"))
        self.assertNotContains(page, "secret name")
        self.assertNotContains(page, "Their Soap")
        # cannot attach a nickname to another business's product
        self.assertEqual(self.client.post(reverse("product_aliases"), {"product": theirs.pk, "alias": "stolen"}).status_code, 404)
        # cannot delete another business's nickname
        foreign = ProductAlias.objects.get(business=other)
        self.assertEqual(self.client.post(reverse("delete_product_alias", args=[foreign.pk])).status_code, 404)
        # the same words may be used by two businesses
        ProductAlias.objects.create(business=self.business, product=self.soap, alias="secret name")

    def test_pos_page_exposes_all_nicknames_even_for_products_not_on_screen(self):
        for i in range(15):
            make_product(self.business, f"Filler {i}")
        old = self.soap  # created first, so on the last page of the grid
        ProductAlias.objects.create(business=self.business, product=old, alias="the blue one")
        html = self.client.get(reverse("sales")).content.decode()
        start = html.index('id="posVoiceAliases"')
        data = json.loads(html[html.index(">", start) + 1: html.index("</script>", start)])
        self.assertEqual(data, [{"id": str(old.pk), "name": "Blue Soap", "aliases": ["the blue one"]}])

    def test_cashier_cannot_manage_nicknames_when_rbac_enforced(self):
        from django.test import override_settings
        cashier, _ = make_tenant("cash", role="Cashier")
        self.client.login(username=cashier.username, password=PASSWORD)
        with override_settings(RBAC_MODE="enforce"):
            from django.test import Client
            c = Client()
            c.login(username=cashier.username, password=PASSWORD)
            self.assertEqual(c.get(reverse("product_aliases")).status_code, 302)


class SalesPageSurvivesMissingNicknameTable(TestCase):
    """The till must open even if the optional nickname table is unavailable (e.g. migration not applied yet)."""

    def test_sales_page_loads_when_nickname_lookup_fails(self):
        from unittest import mock

        from django.db import DatabaseError
        from django.urls import reverse

        from .helpers import PASSWORD, make_tenant
        user, _business = make_tenant("nomig")
        self.client.login(username=user.username, password=PASSWORD)
        with mock.patch("sales.views.pos.ProductAlias.objects") as manager:
            manager.filter.side_effect = DatabaseError("no such table: inventory_productalias")
            with self.assertLogs("sales.views.pos", level="ERROR"):
                response = self.client.get(reverse("sales"))
        self.assertEqual(response.status_code, 200)
