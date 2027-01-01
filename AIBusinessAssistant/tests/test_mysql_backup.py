"""MySQL / MariaDB backups: the built-in dump, mysqldump discovery, and routing from the backup service."""
import datetime
import os
import stat
import tempfile
from decimal import Decimal
from pathlib import Path
from unittest import mock

from django.test import SimpleTestCase

from accounts import backup_service, mysql_backup


class FakeCursor:
    """Enough of a MySQL cursor to dump a two-table database and to record what a restore runs."""
    TABLES = {
        "shop_item": ("CREATE TABLE `shop_item` (\n  `id` int NOT NULL,\n  `name` varchar(50)\n) ENGINE=InnoDB",
                      ["id", "name", "price", "when", "blob"],
                      [(1, "O'Brien; \\ \"x\"\nline2", Decimal("9.50"), datetime.datetime(2026, 1, 2, 3, 4, 5, 6), b"\x00\xff"),
                       (2, None, Decimal("0.00"), None, b"")]),
        "django_migrations": ("CREATE TABLE `django_migrations` (\n  `id` int NOT NULL\n) ENGINE=InnoDB", ["id"], [(1,), (2,)]),
    }

    def __init__(self):
        self.ran, self._rows, self.description = [], [], None

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False

    def execute(self, sql, params=None):
        self.ran.append(sql)
        if "information_schema" in sql:
            self._rows = [(t,) for t in sorted(self.TABLES)]
        elif sql.startswith("SHOW CREATE TABLE"):
            self._rows = [(None, self.TABLES[sql.split("`")[1]][0])]
        elif sql.startswith("SELECT * FROM"):
            create, cols, rows = self.TABLES[sql.split("`")[1]]
            self.description = [(c,) for c in cols]
            self._rows = list(rows)

    def fetchall(self):
        rows, self._rows = self._rows, []
        return rows

    def fetchone(self):
        return self._rows[0]

    def fetchmany(self, n):
        rows, self._rows = self._rows[:n], self._rows[n:]
        return rows


class FakeConnection:
    def __init__(self):
        self.cursors = []

    def cursor(self):
        c = FakeCursor()
        self.cursors.append(c)
        return c


class BuiltInDumpTests(SimpleTestCase):
    def test_values_are_written_safely(self):
        v = mysql_backup.sql_value
        self.assertEqual(v(None), "NULL")
        self.assertEqual(v(True), "1")
        self.assertEqual(v(7), "7")
        self.assertEqual(v(Decimal("9.50")), "9.50")
        self.assertEqual(v(b"\x00\xff"), "X'00ff'")
        self.assertEqual(v(datetime.date(2026, 1, 2)), "'2026-01-02'")
        self.assertEqual(v("O'Brien\\ \n"), "'O\\'Brien\\\\ \\n'")
        self.assertNotIn("\n", v("a\nb\rc"))

    def test_dump_has_structure_rows_and_markers_then_restores_the_same_statements(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "d.sql"
            mysql_backup.dump_python(FakeConnection(), path)
            text = path.read_text(encoding="utf-8")
            self.assertTrue(mysql_backup.looks_like_dump(path))
            for needle in ("DROP TABLE IF EXISTS `shop_item`", "CREATE TABLE `shop_item`", "INSERT INTO `shop_item` (`id`, `name`",
                           "O\\'Brien; \\\\ \"x\"\\nline2", "X'00ff'", "NULL", "SET FOREIGN_KEY_CHECKS=0"):
                self.assertIn(needle, text)
            fake = FakeConnection()
            mysql_backup.restore_python(fake, path)
            ran = fake.cursors[0].ran
            self.assertEqual(ran[0], "SET NAMES utf8mb4")
            self.assertEqual(ran[-1], "SET UNIQUE_CHECKS=1")
            self.assertTrue(any(s.startswith("CREATE TABLE `shop_item`") for s in ran))
            insert = [s for s in ran if s.startswith("INSERT INTO `shop_item`")][0]
            self.assertIn("'O\\'Brien; \\\\ \"x\"\\nline2'", insert)       # the value round-trips with its newline escaped
            self.assertNotIn(";\n", insert)

    def test_many_rows_are_split_into_several_inserts(self):
        rows = [(i,) for i in range(450)]
        with mock.patch.dict(FakeCursor.TABLES, {"django_migrations": (FakeCursor.TABLES["django_migrations"][0], ["id"], rows)}):
            with tempfile.TemporaryDirectory() as tmp:
                path = Path(tmp) / "d.sql"
                mysql_backup.dump_python(FakeConnection(), path)
                self.assertEqual(path.read_text(encoding="utf-8").count("INSERT INTO `django_migrations`"), 3)

    def test_a_dump_from_another_tool_needs_the_mysql_program(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "x.sql"
            path.write_text("CREATE TABLE django_migrations (id int);\n", encoding="utf-8")
            with self.assertRaises(mysql_backup.MySQLBackupError):
                mysql_backup.restore_python(FakeConnection(), path)


class ToolTests(SimpleTestCase):
    def fake_tool(self, tmp, body):
        path = Path(tmp) / "mysqldump"
        path.write_text("#!/bin/sh\n" + body, encoding="utf-8")
        path.chmod(path.stat().st_mode | stat.S_IEXEC)
        return str(path)

    CFG = {"NAME": "shop", "USER": "root", "PASSWORD": "p@ss\"word", "HOST": "localhost", "PORT": "3306"}

    def test_tool_is_found_from_the_environment(self):
        with tempfile.TemporaryDirectory() as tmp:
            tool = self.fake_tool(tmp, "exit 0\n")
            with mock.patch.dict(os.environ, {"MYSQLDUMP_PATH": tool}):
                self.assertEqual(mysql_backup.find_tool(["mysqldump"], "MYSQLDUMP_PATH"), tool)

    def test_password_never_appears_on_the_command_line(self):
        with tempfile.TemporaryDirectory() as tmp:
            log = Path(tmp) / "argv.txt"
            tool = self.fake_tool(tmp, f'echo "$@" > {log}\nfor a in "$@"; do case "$a" in --result-file) ;; esac; done\n'
                                       f'dest=""; prev=""; for a in "$@"; do [ "$prev" = "--result-file" ] && dest="$a"; prev="$a"; done\n'
                                       'echo "-- dump django_migrations" > "$dest"\n')
            dest = Path(tmp) / "out.sql"
            mysql_backup.dump_with_tool(self.CFG, dest, tool)
            argv = log.read_text()
            self.assertNotIn("p@ss", argv)
            self.assertIn("--defaults-extra-file=", argv)
            self.assertIn("--single-transaction", argv)
            self.assertTrue(dest.exists())

    def test_failing_tool_falls_back_to_the_built_in_dump(self):
        with tempfile.TemporaryDirectory() as tmp:
            tool = self.fake_tool(tmp, 'echo "Access denied" >&2\nexit 2\n')
            dest = Path(tmp) / "out.sql"
            with mock.patch.dict(os.environ, {"MYSQLDUMP_PATH": tool}):
                used = mysql_backup.write_backup(FakeConnection(), self.CFG, dest)
            self.assertEqual(used, "built-in")
            self.assertTrue(mysql_backup.looks_like_dump(dest))

    def test_tool_error_is_reported(self):
        with tempfile.TemporaryDirectory() as tmp:
            tool = self.fake_tool(tmp, 'echo "Access denied" >&2\nexit 2\n')
            with self.assertRaises(mysql_backup.MySQLBackupError) as ctx:
                mysql_backup.dump_with_tool(self.CFG, Path(tmp) / "o.sql", tool)
            self.assertIn("Access denied", str(ctx.exception))


class ServiceRoutingTests(SimpleTestCase):
    def test_mysql_engine_is_now_supported(self):
        def fake_writer(connection, cfg, dest):
            Path(dest).write_text("-- dump django_migrations\n", encoding="utf-8")
            return "built-in"
        cfg = {"ENGINE": "django.db.backends.mysql", "NAME": "shop", "USER": "u", "PASSWORD": "p", "HOST": "h", "PORT": "3306"}
        with tempfile.TemporaryDirectory() as tmp, \
                mock.patch.object(backup_service.connection, "settings_dict", cfg), \
                mock.patch.object(backup_service.connection, "ensure_connection"), \
                mock.patch("accounts.mysql_backup.write_backup", fake_writer):
            target = backup_service.create_backup(tmp, keep_days=0)
            self.assertTrue(target.name.endswith(".sql.gz"))
            self.assertGreater(target.stat().st_size, 0)

    def test_other_engines_still_refused(self):
        with tempfile.TemporaryDirectory() as tmp, \
                mock.patch.object(backup_service.connection, "settings_dict", {"ENGINE": "django.db.backends.oracle"}):
            with self.assertRaises(backup_service.BackupError):
                backup_service.create_backup(tmp)
