"""The activity log records the previously silent actions, with before/after values, and cannot be rewritten."""
from django.test import TestCase
from django.urls import reverse

from accounts.models import AuditLog, StaffProfile
from catalog.models import Category
from inventory.models import ProductAlias, Supplier, Warehouse, StockTransfer
from sales.models import Discount, Tax

from .helpers import PASSWORD, make_product, make_tenant
from .test_rbac import add_staff


class Base(TestCase):
    def setUp(self):
        self.user, self.business = make_tenant("aud")
        self.client.login(username=self.user.username, password=PASSWORD)

    def last(self, action):
        return AuditLog.objects.filter(action=action).order_by("-id").first()


class RecordedActionsTests(Base):
    def test_supplier_lifecycle(self):
        self.client.post(reverse("create_supplier"), {"name": "Acme", "phone": "0200000000", "email": "a@b.co",
                                                      "address": "x", "country": "Ghana", "payment_terms": "cash", "credit_limit": "0",
                                                      "rating": "3", "is_active": "on", "notes": ""})
        s = Supplier.objects.get(business=self.business)
        self.assertIn("Acme", self.last("Supplier Created").description)
        self.client.post(reverse("update_supplier", args=[s.pk]), {"name": "Acme Ltd", "phone": "0200000000", "email": "a@b.co",
                                                                    "address": "x", "country": "Ghana", "payment_terms": "cash", "credit_limit": "0",
                                                                    "rating": "3", "is_active": "on", "notes": ""})
        self.assertIn("changed: name", self.last("Supplier Updated").description)
        self.client.post(reverse("delete_supplier", args=[s.pk]))
        self.assertIn("Acme Ltd", self.last("Supplier Deleted").description)

    def test_category_lifecycle(self):
        self.client.post(reverse("category_create"), {"name": "Drinks", "description": "", "icon": "", "color": "#4f46e5", "sort_order": "0", "is_active": "on"})
        c = Category.objects.get(business=self.business)
        self.assertTrue(self.last("Category Created"))
        self.client.post(reverse("edit_category", args=[c.pk]), {"name": "Beverages", "description": "", "icon": "", "color": "#4f46e5", "sort_order": "0", "is_active": "on"})
        self.assertIn("Beverages", self.last("Category Updated").description)
        self.client.post(reverse("delete_category", args=[c.pk]))
        self.assertTrue(self.last("Category Deleted"))

    def test_warehouses_and_transfers(self):
        self.client.post(reverse("warehouse_create"), {"name": "Main", "code": "M1", "is_active": "on"})
        self.client.post(reverse("warehouse_create"), {"name": "Shop", "code": "S1", "is_active": "on"})
        main, shop = Warehouse.objects.filter(business=self.business).order_by("id")[:2]
        self.assertTrue(self.last("Warehouse Created"))
        p = make_product(self.business, "Soap", stock=10)
        self.client.post(reverse("transfer_create"), {"source_warehouse": main.pk, "destination_warehouse": shop.pk,
                                                      "product_id": [p.pk], f"qty_{p.pk}": "3"})
        t = StockTransfer.objects.get(business=self.business)
        self.assertIn("3 unit", self.last("Stock Transfer Created").description)
        self.client.post(reverse("transfer_cancel", args=[t.pk]))
        self.assertIn(t.reference_number, self.last("Stock Transfer Cancelled").description)
        self.client.post(reverse("warehouse_delete", args=[shop.pk]))
        self.assertTrue(self.last("Warehouse Deleted"))

    def test_tax_and_discount_changes_show_old_and_new_rate(self):
        tax = Tax.objects.create(business=self.business, name="VAT", tax_percentage=10, active=True)
        self.client.post(reverse("update_tax", args=[tax.pk]), {"name": "VAT", "tax_percentage": "15", "active": "on"})
        self.assertIn("10", self.last("Update Tax").description)
        self.assertIn("15", self.last("Update Tax").description)
        self.assertRegex(self.last("Update Tax").description, r"10(\.00)?% -> 15(\.00)?%")

    def test_nicknames(self):
        p = make_product(self.business, "Soap")
        self.client.post(reverse("product_aliases"), {"product": p.pk, "alias": "the green one"})
        self.assertIn("the green one", self.last("Product Nickname Added").description)
        a = ProductAlias.objects.get(business=self.business)
        self.client.post(reverse("delete_product_alias", args=[a.pk]))
        self.assertTrue(self.last("Product Nickname Removed"))

    def test_staff_role_change_shows_from_and_to(self):
        staff = add_staff(self.business, "Cashier", "till1")
        profile = StaffProfile.objects.get(staff=staff)
        self.client.post(reverse("update_staff", args=[profile.pk]), {
            "username": staff.username, "first_name": "T", "last_name": "One", "email": "t@x.co",
            "role_type": "Branch Manager", "is_active": "on", "address": "a", "contact": "1"})
        desc = (self.last("Staff Updated") or AuditLog()).description or ""
        self.assertIn("role Cashier -> Branch Manager", desc)
        self.assertNotIn("password", desc.lower())


class AppendOnlyTests(Base):
    def setUp(self):
        super().setUp()
        self.entry = AuditLog.objects.create(user=self.user, action="Test", description="original")

    def test_entries_cannot_be_edited_or_deleted(self):
        self.entry.description = "tampered"
        with self.assertRaises(PermissionError):
            self.entry.save()
        with self.assertRaises(PermissionError):
            self.entry.delete()
        with self.assertRaises(PermissionError):
            AuditLog.objects.filter(pk=self.entry.pk).update(description="tampered")
        with self.assertRaises(PermissionError):
            AuditLog.objects.all().delete()
        self.assertEqual(AuditLog.objects.get(pk=self.entry.pk).description, "original")

    def test_deleting_a_staff_member_keeps_what_the_log_says_about_them(self):
        staff = add_staff(self.business, "Cashier", "leaver")
        profile = StaffProfile.objects.get(staff=staff)
        entry = AuditLog.objects.create(user=self.user, action="Staff Updated", description="about leaver", object_id=profile.pk,
                                        content_type=__import__("django.contrib.contenttypes.models", fromlist=["ContentType"]).ContentType.objects.get_for_model(profile))
        profile.delete()
        staff.delete()
        self.assertTrue(AuditLog.objects.filter(pk=entry.pk).exists())

    def test_deleting_a_user_keeps_their_entries(self):
        other, _ = make_tenant("gone")
        AuditLog.objects.create(user=other, action="Sale Completed", description="by gone")
        other.delete()
        self.assertTrue(AuditLog.objects.filter(description="by gone", user__isnull=True).exists())
