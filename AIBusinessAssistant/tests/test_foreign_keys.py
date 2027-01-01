"""Foreign-key tools: find missing database links and rows that point at nothing (never changes data)."""
from io import StringIO
from unittest import mock

from django.core.management import CommandError, call_command
from django.db import connection
from django.test import TestCase, TransactionTestCase

from accounts import fk_tools
from inventory.models import Inventory
from sales.models import Sale, SaleItem

from .helpers import make_product, make_tenant


class PlanTests(TestCase):
    def test_every_expected_link_is_found_and_present_on_a_normal_database(self):
        rows = fk_tools.plan(connection)
        self.assertGreater(len(rows), 40)
        self.assertEqual({r["state"] for r in rows}, {"present"})

    def test_missing_links_are_reported_as_safe_when_there_are_no_orphans(self):
        rows = fk_tools.plan(connection, only_app="sales", existing=lambda c, t: set())
        self.assertTrue(rows)
        self.assertEqual({r["state"] for r in rows}, {"missing"})

    def test_an_app_filter_limits_the_check(self):
        rows = fk_tools.plan(connection, only_app="catalog")
        self.assertTrue(rows)
        self.assertTrue(all(r["model"].startswith("catalog.") for r in rows))

    def test_constraint_names_are_short_and_stable(self):
        a = fk_tools.constraint_name("inventory_inventorystockhistory", "business_id")
        self.assertEqual(a, fk_tools.constraint_name("inventory_inventorystockhistory", "business_id"))
        self.assertLessEqual(len(a), 64)
        self.assertNotEqual(a, fk_tools.constraint_name("inventory_inventorystockhistory", "product_id"))

    def test_sql_is_quoted_and_complete(self):
        row = {"table": "sales_saleitem", "column": "sale_id", "parent": "sales_sale", "parent_column": "id"}
        executed = []
        fake = mock.MagicMock()
        fake.cursor.return_value.__enter__.return_value.execute = executed.append
        fk_tools.add_constraint(fake, row)
        self.assertEqual(len(executed), 1)
        self.assertIn("ALTER TABLE `sales_saleitem` ADD CONSTRAINT `fk_sales_saleitem_sale_id_", executed[0])
        self.assertTrue(executed[0].endswith("FOREIGN KEY (`sale_id`) REFERENCES `sales_sale` (`id`)"))


class OrphanTests(TransactionTestCase):
    def test_rows_pointing_at_nothing_are_counted_with_examples_and_left_alone(self):
        user, business = make_tenant("fk")
        product = make_product(business, "Soap", stock=5)
        sale = Sale.objects.create(business=business, total=10, subtotal=10)
        item = SaleItem.objects.create(sale=sale, product=product, quantity=1, price=10, total=10)
        with connection.constraint_checks_disabled():
            Sale.objects.filter(pk=sale.pk)._raw_delete(Sale.objects.db)     # leaves the item pointing at nothing
        field = SaleItem._meta.get_field("sale")
        n, sample = fk_tools.count_orphans(connection, SaleItem, field)
        self.assertEqual((n, sample), (1, [item.pk]))
        rows = fk_tools.plan(connection, only_app="sales", existing=lambda c, t: set())
        by = {(r["table"], r["column"]): r for r in rows}
        self.assertEqual(by[("sales_saleitem", "sale_id")]["state"], "orphans")
        self.assertEqual(SaleItem.objects.filter(pk=item.pk).count(), 1)          # nothing was deleted
        self.assertTrue(Inventory.objects.filter(pk=product.pk).exists())

    def test_command_refuses_on_databases_that_make_their_own_links(self):
        with self.assertRaises(CommandError):
            call_command("add_foreign_keys", stdout=StringIO())


class FixOrphansTests(TransactionTestCase):
    def make_orphan_item(self):
        user, business = make_tenant("fixo")
        product = make_product(business, "Soap", stock=5)
        sale = Sale.objects.create(business=business, total=10, subtotal=10)
        item = SaleItem.objects.create(sale=sale, product=product, quantity=1, price=10, total=10)
        with connection.constraint_checks_disabled():
            Sale.objects.filter(pk=sale.pk)._raw_delete(Sale.objects.db)
        return item

    def run_command(self, *args):
        import tempfile
        out = StringIO()
        with tempfile.TemporaryDirectory() as tmp, mock.patch.object(fk_tools, "existing_fk_columns", lambda c, t: set()):
            call_command("fix_orphans", "--app", "sales", "--backup-dir", tmp, *args, stdout=out)
            import os
            files = os.listdir(tmp)
        return out.getvalue(), files

    def test_dry_run_shows_the_rows_and_changes_nothing(self):
        item = self.make_orphan_item()
        text, files = self.run_command()
        self.assertIn("sales_saleitem.sale_id", text)
        self.assertIn(f"id {item.pk}", text)
        self.assertIn("dry run", text)
        self.assertEqual(files, [])
        self.assertTrue(SaleItem.objects.filter(pk=item.pk).exists())

    def test_apply_saves_a_copy_then_removes_the_row(self):
        item = self.make_orphan_item()
        text, files = self.run_command("--apply")
        self.assertFalse(SaleItem.objects.filter(pk=item.pk).exists())
        self.assertEqual(len(files), 1)
        self.assertIn("loaddata", text)

    def test_a_link_that_may_be_empty_is_emptied_not_deleted(self):
        from sales.models import Tax
        user, business = make_tenant("fixn")
        tax = Tax.objects.create(business=business, name="VAT", tax_percentage=10)
        sale = Sale.objects.create(business=business, total=10, subtotal=10, tax=tax)
        with connection.constraint_checks_disabled():
            Tax.objects.filter(pk=tax.pk)._raw_delete(Tax.objects.db)
        text, files = self.run_command("--apply")
        sale.refresh_from_db()
        self.assertIsNone(sale.tax_id)
        self.assertEqual(len(files), 1)

    def test_nothing_to_fix(self):
        out = StringIO()
        call_command("fix_orphans", stdout=out)
        self.assertIn("Nothing to fix", out.getvalue())
