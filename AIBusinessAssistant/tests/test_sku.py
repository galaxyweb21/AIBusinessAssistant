from django.db import IntegrityError, transaction
from django.test import TestCase

from inventory.forms import InventoryForm
from inventory.models import Inventory

from .helpers import make_product, make_tenant


class SkuPerBusinessTests(TestCase):
    def setUp(self):
        _, self.a = make_tenant("skua")
        _, self.b = make_tenant("skub")

    def test_two_businesses_may_use_the_same_sku(self):
        one = make_product(self.a, "Soap")
        Inventory.objects.filter(pk=one.pk).update(sku="001")
        two = make_product(self.b, "Soap")
        Inventory.objects.filter(pk=two.pk).update(sku="001")
        self.assertEqual(Inventory.objects.filter(sku="001").count(), 2)

    def test_the_database_still_refuses_a_duplicate_inside_one_business(self):
        one, two = make_product(self.a, "One"), make_product(self.a, "Two")
        Inventory.objects.filter(pk=one.pk).update(sku="DUP")
        with self.assertRaises(IntegrityError), transaction.atomic():
            Inventory.objects.filter(pk=two.pk).update(sku="DUP")

    def test_products_without_a_sku_are_not_treated_as_duplicates(self):
        for name in ("X", "Y"):
            p = make_product(self.a, name)
            Inventory.objects.filter(pk=p.pk).update(sku=None)
        self.assertEqual(Inventory.objects.filter(business=self.a, sku__isnull=True).count(), 2)

    def test_form_gives_a_friendly_error_for_a_duplicate_in_the_same_business_only(self):
        taken = make_product(self.a, "Taken")
        Inventory.objects.filter(pk=taken.pk).update(sku="MINE")
        form = InventoryForm({"product_name": "New", "sku": "MINE"}, business=self.a)
        self.assertFalse(form.is_valid())
        self.assertIn("already uses this SKU", " ".join(form.errors["sku"]))
        other = InventoryForm({"product_name": "New", "sku": "MINE"}, business=self.b)
        other.is_valid()
        self.assertNotIn("sku", other.errors)                       # another business may use it
        own = InventoryForm({"product_name": "Taken", "sku": "MINE"}, instance=Inventory.objects.get(pk=taken.pk), business=self.a)
        own.is_valid()
        self.assertNotIn("sku", own.errors)                         # editing a product keeps its own SKU
