"""SKU uniqueness on every database, MySQL strict-mode option, and "today" counters without the __date lookup."""
import datetime

from django.db import IntegrityError, connection, transaction
from django.db.migrations.executor import MigrationExecutor
from django.test import SimpleTestCase, TestCase, TransactionTestCase
from django.urls import reverse
from django.utils import timezone

from AIBusinessAssistant.dbopts import STRICT_SQL, apply_mysql_strict_mode
from dashboard.sales_scope import day_range
from inventory.models import Inventory, InventoryStockHistory

from .helpers import PASSWORD, make_product, make_tenant
from .test_rbac import add_staff

BEFORE = ("inventory", "0005_inventorystockhistory_stockhist_biz_created_idx")
AFTER = ("inventory", "0006_sku_unique_on_every_database")


class SkuConstraintTests(TestCase):
    def setUp(self):
        self.user, self.business = make_tenant("sku1")
        self.other_user, self.other = make_tenant("sku2")

    def test_duplicate_sku_in_one_business_is_refused_by_the_database(self):
        make_product(self.business, "A", stock=1)
        Inventory.objects.filter(business=self.business).update(sku="X1")
        b = make_product(self.business, "B", stock=1)
        with self.assertRaises(IntegrityError), transaction.atomic():
            Inventory.objects.filter(pk=b.pk).update(sku="X1")

    def test_same_sku_in_another_business_and_many_empty_skus_are_fine(self):
        a = make_product(self.business, "A", stock=1)
        Inventory.objects.filter(pk=a.pk).update(sku="X1")
        c = make_product(self.other, "C", stock=1)
        Inventory.objects.filter(pk=c.pk).update(sku="X1")
        d = make_product(self.business, "D", stock=1)
        e = make_product(self.business, "E", stock=1)
        Inventory.objects.filter(pk__in=[d.pk, e.pk]).update(sku=None)          # two products with no SKU at all
        self.assertEqual(Inventory.objects.filter(business=self.business, sku__isnull=True).count(), 2)


class SkuMigrationTests(TransactionTestCase):
    def setUp(self):
        MigrationExecutor(connection).migrate([BEFORE])
        self.addCleanup(lambda: MigrationExecutor(connection).migrate([AFTER]))

    def products(self, *skus):
        executor = MigrationExecutor(connection)
        apps = executor.loader.project_state([BEFORE]).apps
        Business = apps.get_model("business", "Business")
        User = apps.get_model("auth", "User")
        Inventory_ = apps.get_model("inventory", "Inventory")
        user = User.objects.create(username="mig-owner")
        business = Business.objects.create(owner=user, name="Mig")
        return [Inventory_.objects.create(business=business, product_name=f"P{i}", sku=sku, stock_quantity=1, cost_price=1, selling_price=2) for i, sku in enumerate(skus)]

    def test_empty_skus_become_none_and_the_migration_runs(self):
        items = self.products("", "A")
        MigrationExecutor(connection).migrate([AFTER])
        self.assertEqual(sorted(Inventory.objects.filter(pk__in=[i.pk for i in items]).values_list("sku", flat=True), key=str), ["A", None])

    def test_real_duplicates_stop_the_migration_with_a_readable_list(self):
        with connection.cursor() as c:                                # MySQL never had the old constraint: imitate that
            c.execute("DROP INDEX inventory_unique_sku_per_business")
        self.products("DUP", "DUP")
        with self.assertRaises(RuntimeError) as ctx:
            MigrationExecutor(connection).migrate([AFTER])
        self.assertIn("SKU 'DUP'", str(ctx.exception))
        self.assertIn("P0", str(ctx.exception))
        self.assertIn("P1", str(ctx.exception))
        Inventory.objects.filter(product_name="P1").update(sku="OK")          # fixing the data lets it through
        with connection.cursor() as c:
            c.execute("CREATE UNIQUE INDEX inventory_unique_sku_per_business ON inventory_inventory (business_id, sku) WHERE sku IS NOT NULL")
        MigrationExecutor(connection).migrate([AFTER])


class StrictModeTests(SimpleTestCase):
    def test_mysql_gets_strict_mode_and_keeps_other_options(self):
        dbs = {"default": {"ENGINE": "django.db.backends.mysql", "OPTIONS": {"charset": "utf8mb4"}}}
        apply_mysql_strict_mode(dbs)
        self.assertEqual(dbs["default"]["OPTIONS"], {"charset": "utf8mb4", "init_command": STRICT_SQL})

    def test_other_engines_and_an_existing_choice_are_left_alone(self):
        sqlite = {"default": {"ENGINE": "django.db.backends.sqlite3"}}
        apply_mysql_strict_mode(sqlite)
        self.assertNotIn("OPTIONS", sqlite["default"])
        mine = {"default": {"ENGINE": "django.db.backends.mysql", "OPTIONS": {"init_command": "SET x=1"}}}
        apply_mysql_strict_mode(mine)
        self.assertEqual(mine["default"]["OPTIONS"]["init_command"], "SET x=1")

    def test_can_be_switched_off(self):
        dbs = {"default": {"ENGINE": "django.db.backends.mysql"}}
        apply_mysql_strict_mode(dbs, enabled=False)
        self.assertNotIn("OPTIONS", dbs["default"])


class TodayCounterTests(TestCase):
    def setUp(self):
        self.user, self.business = make_tenant("today")
        self.soap = make_product(self.business, "Soap", stock=5)
        self.client.login(username=self.user.username, password=PASSWORD)

    def test_day_range_covers_exactly_the_local_day(self):
        d = timezone.localdate()
        r = day_range("received_at", d, d)
        self.assertEqual(set(r), {"received_at__gte", "received_at__lt"})
        self.assertEqual(r["received_at__lt"] - r["received_at__gte"], datetime.timedelta(days=1))

    def test_staff_joined_today_counts_new_staff_not_old(self):
        base = self.client.get(reverse("register_staff")).context["today_staff"]
        add_staff(self.business, "Cashier", "newbie")
        old = add_staff(self.business, "Cashier", "veteran")
        type(old).objects.filter(pk=old.pk).update(date_joined=timezone.now() - datetime.timedelta(days=9))
        self.assertEqual(self.client.get(reverse("register_staff")).context["today_staff"], base + 1)

    def test_history_page_counts_only_todays_movements(self):
        before = self.client.get(reverse("inventory_history")).context["today_movements"]
        row = InventoryStockHistory.objects.create(business=self.business, inventory=self.soap, action_type="adjustment",
                                                   previous_stock=5, quantity=1, new_stock=6)
        self.assertEqual(self.client.get(reverse("inventory_history")).context["today_movements"], before + 1)
        InventoryStockHistory.objects.filter(pk=row.pk).update(created_at=timezone.now() - datetime.timedelta(days=3))
        self.assertEqual(self.client.get(reverse("inventory_history")).context["today_movements"], before)


class AliasPagingTests(TestCase):
    def setUp(self):
        from inventory.models import ProductAlias
        self.user, self.business = make_tenant("aliaspg")
        self.client.login(username=self.user.username, password=PASSWORD)
        self.product = make_product(self.business, "Soap", stock=5)
        self.other = make_product(self.business, "Rice", stock=5)
        for i in range(30):
            ProductAlias.objects.create(business=self.business, product=self.product, alias=f"nick{i:02d}", alias_key=f"nick{i:02d}")
        ProductAlias.objects.create(business=self.business, product=self.other, alias="grain", alias_key="grain")

    def test_the_list_is_paged_and_searchable(self):
        resp = self.client.get(reverse("product_aliases"))
        self.assertEqual(len(resp.context["aliases"]), 25)
        self.assertEqual(resp.context["page_obj"].paginator.num_pages, 2)
        page2 = self.client.get(reverse("product_aliases"), {"page": 2})
        self.assertEqual(len(page2.context["aliases"]), 6)
        found = self.client.get(reverse("product_aliases"), {"q": "grain"})
        self.assertEqual([a.alias for a in found.context["aliases"]], ["grain"])
        by_product = self.client.get(reverse("product_aliases"), {"q": "rice"})
        self.assertEqual(len(by_product.context["aliases"]), 1)

    def test_bad_page_numbers_and_other_businesses_are_safe(self):
        from inventory.models import ProductAlias
        other_user, other = make_tenant("aliaspg2")
        theirs = make_product(other, "Theirs", stock=1)
        ProductAlias.objects.create(business=other, product=theirs, alias="secret", alias_key="secret")
        for page in ("abc", "999", "-1"):
            self.assertEqual(self.client.get(reverse("product_aliases"), {"page": page}).status_code, 200)
        self.assertNotContains(self.client.get(reverse("product_aliases"), {"q": "secret"}), "secret</td>")


class PageWeightTests(SimpleTestCase):
    """The big pages keep their styles and scripts in cached static files, not inline in every response."""

    PAGES = {"templates/sales/sales.html": ("pos-page", 30000), "templates/dashboard/index.html": ("dashboard-page", 20000),
             "templates/sales/view_sales.html": ("sales-history-page", 25000), "templates/catalog/categories/category_list.html": ("category-page", 20000),
             "templates/base/users_sidebar/admin_sidebar.html": ("sidebar", 25000)}

    def test_no_inline_style_blocks_and_a_size_budget(self):
        from pathlib import Path
        root = Path(__file__).resolve().parents[2]
        for rel, (name, budget) in self.PAGES.items():
            text = (root / rel).read_text(encoding="utf-8")
            self.assertNotIn("<style", text, rel)
            self.assertLess(len(text), budget, rel)
            self.assertIn(f"css/{name}.css", text, rel) if name != "sidebar" else self.assertIn("css/sidebar.css", text)
            self.assertTrue((root / "static" / "css" / f"{name}.css").is_file(), name)


class QuickModeTests(SimpleTestCase):
    def test_browser_tests_are_tagged_so_quick_mode_really_skips_them(self):
        from .test_browser import BrowserTests
        self.assertIn("browser", BrowserTests.tags)

    def test_run_tests_script_maps_its_modes(self):
        import importlib.util
        from pathlib import Path
        spec = importlib.util.spec_from_file_location("run_tests", Path(__file__).resolve().parents[2] / "run_tests.py")
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        self.assertEqual(module.MODES["quick"], ["AIBusinessAssistant.tests", "--exclude-tag=browser"])
        self.assertEqual(module.MODES["browser"], ["AIBusinessAssistant.tests", "--tag=browser"])
        self.assertEqual(module.MODES["full"], ["AIBusinessAssistant.tests"])


class RoleBadgeTests(TestCase):
    def setUp(self):
        self.user, self.business = make_tenant("roles")
        self.client.login(username=self.user.username, password=PASSWORD)

    def test_each_role_gets_its_own_badge_class(self):
        for role, cls in (("Admin", "role-admin"), ("Branch Manager", "role-manager"), ("Sales", "role-sales"), ("Cashier", "role-cashier")):
            add_staff(self.business, role, "u-" + cls)
        html = self.client.get(reverse("staff_list")).content.decode()
        for cls, label in (("role-admin", "Admin"), ("role-manager", "Branch Manager"), ("role-sales", "Sales"), ("role-cashier", "Cashier")):
            self.assertIn(f'role-badge {cls}">{label}</span>', html)

    def test_badge_text_is_readable_on_both_themes(self):
        import re
        from pathlib import Path
        css = (Path(__file__).resolve().parents[2] / "static" / "css" / "role-badges.css").read_text()

        def lum(hex_):
            r, g, b = (int(hex_[i:i + 2], 16) / 255 for i in (1, 3, 5))
            f = lambda c: c / 12.92 if c <= 0.03928 else ((c + 0.055) / 1.055) ** 2.4
            return 0.2126 * f(r) + 0.7152 * f(g) + 0.0722 * f(b)

        def ratio(a, b):
            la, lb = sorted((lum(a), lum(b)), reverse=True)
            return (la + 0.05) / (lb + 0.05)

        pairs = re.findall(r"--rb-bg: (#[0-9a-f]{6}); --rb-fg: (#[0-9a-f]{6});", css)
        self.assertEqual(len(pairs), 10)                                  # base + 4 roles, light and dark
        for bg, fg in pairs:
            self.assertGreaterEqual(ratio(bg, fg), 4.5, (bg, fg))
        self.assertNotRegex(css, r"role-(admin|manager|sales|cashier)[^}]*(#dc2626|#ef4444|#f59e0b)")      # roles are not warnings


class StaleTestsFolderTests(SimpleTestCase):
    def test_an_old_tests_folder_next_to_manage_py_is_noticed(self):
        import importlib.util
        import tempfile
        from pathlib import Path
        spec = importlib.util.spec_from_file_location("run_tests2", Path(__file__).resolve().parents[2] / "run_tests.py")
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        with tempfile.TemporaryDirectory() as tmp:
            self.assertIsNone(module.stale_tests_folder(tmp))
            (Path(tmp) / "tests").mkdir()
            self.assertEqual(module.stale_tests_folder(tmp), Path(tmp) / "tests")


class ConvertInnoDBTests(SimpleTestCase):
    def run_command(self, vendor, tables, *args, fail=()):
        import io
        from unittest import mock

        from django.core.management import call_command
        executed = []

        class Cursor:
            def __enter__(self):
                return self

            def __exit__(self, *a):
                return False

            def execute(self, sql):
                executed.append(sql)
                if any(f in sql for f in fail):
                    raise RuntimeError("table is marked as crashed")

        conn = mock.MagicMock(vendor=vendor)
        conn.cursor = lambda: Cursor()
        out, err = io.StringIO(), io.StringIO()
        remaining = [t for t in tables if t in fail]
        with mock.patch("accounts.management.commands.convert_innodb.connection", conn), \
                mock.patch("accounts.management.commands.convert_innodb.non_innodb_tables", side_effect=[list(tables), remaining]):
            call_command("convert_innodb", *args, stdout=out, stderr=err)
        return executed, out.getvalue(), err.getvalue()

    def test_default_is_a_dry_run(self):
        executed, out, _ = self.run_command("mysql", ["a_table", "b_table"])
        self.assertEqual(executed, [])
        self.assertIn("a_table", out)
        self.assertIn("dry run", out)

    def test_apply_converts_each_table_and_keeps_going_after_a_failure(self):
        executed, out, err = self.run_command("mysql", ["a_table", "b_table"], "--apply", fail=("a_table",))
        self.assertEqual(executed, ["ALTER TABLE `a_table` ENGINE=InnoDB", "ALTER TABLE `b_table` ENGINE=InnoDB"])
        self.assertIn("FAILED a_table", err)
        self.assertIn("converted b_table", out)
        self.assertIn("REPAIR TABLE", out)

    def test_other_databases_are_refused(self):
        from django.core.management.base import CommandError
        with self.assertRaises(CommandError):
            self.run_command("sqlite", [])
