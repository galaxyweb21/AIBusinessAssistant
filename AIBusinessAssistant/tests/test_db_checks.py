"""The InnoDB health check warns on MySQL tables that are not InnoDB, and stays silent otherwise."""
from unittest import mock

from django.test import SimpleTestCase

from accounts import db_checks


class FakeCursor:
    def __init__(self, rows):
        self.rows = rows

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False

    def execute(self, sql):
        self.sql = sql

    def fetchall(self):
        return self.rows


class FakeConnection:
    def __init__(self, vendor, rows=()):
        self.vendor, self.rows = vendor, list(rows)

    def cursor(self):
        return FakeCursor(self.rows)


class InnoDBCheckTests(SimpleTestCase):
    databases = {"default"}

    def run_check(self, conn):
        with mock.patch.object(db_checks, "connections", {"default": conn}):
            return db_checks.check_innodb(None, databases=["default"])

    def test_myisam_tables_of_this_project_are_reported(self):
        conn = FakeConnection("mysql", [("dashboard_businessalert", "MyISAM"), ("sales_sale", "InnoDB"), ("someone_elses", "MyISAM")])
        found = self.run_check(conn)
        self.assertEqual(len(found), 1)
        self.assertEqual(found[0].id, "accounts.W001")
        self.assertIn("dashboard_businessalert", found[0].msg)
        self.assertNotIn("someone_elses", found[0].msg)

    def test_all_innodb_is_silent(self):
        self.assertEqual(self.run_check(FakeConnection("mysql", [("sales_sale", "InnoDB")])), [])

    def test_other_databases_are_not_checked(self):
        self.assertEqual(self.run_check(FakeConnection("postgresql", [("sales_sale", "MyISAM")])), [])

    def test_a_failing_check_never_breaks_startup(self):
        class Broken(FakeConnection):
            def cursor(self):
                raise RuntimeError("no access")
        self.assertEqual(self.run_check(Broken("mysql")), [])
