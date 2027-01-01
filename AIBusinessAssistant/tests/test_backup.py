import gzip
import json
import os
import sqlite3
import tempfile
import time
from pathlib import Path
from unittest import mock

from django.core.management import call_command
from django.core.management.base import CommandError
from django.db import connection
from django.test import TransactionTestCase


class BackupCommandTests(TransactionTestCase):
    def _run(self, directory, **kw):
        call_command("backup_database", output_dir=directory, **kw)

    def test_sqlite_backup_is_valid_and_private(self):
        if "sqlite" not in connection.settings_dict["ENGINE"]:
            self.skipTest("sqlite only")
        from .helpers import make_tenant
        make_tenant("alpha")
        with tempfile.TemporaryDirectory() as d:
            self._run(d)
            files = list(Path(d).glob("db-*.sqlite3.gz"))
            self.assertEqual(len(files), 1)
            self.assertEqual(oct(files[0].stat().st_mode & 0o777), "0o600")
            raw = Path(d) / "restored.sqlite3"
            raw.write_bytes(gzip.open(files[0]).read())
            con = sqlite3.connect(raw)
            self.assertEqual(con.execute("select count(*) from auth_user").fetchone()[0], 1)
            con.close()
            self.assertEqual([p.name for p in Path(d).iterdir() if p.suffix == ".sqlite3" and "restored" not in p.name], [])

    def test_old_backups_are_pruned_but_new_one_kept(self):
        if "sqlite" not in connection.settings_dict["ENGINE"]:
            self.skipTest("sqlite only")
        with tempfile.TemporaryDirectory() as d:
            old = Path(d) / "db-20200101-000000.sqlite3.gz"
            old.write_bytes(b"x")
            os.utime(old, (time.time() - 40 * 86400,) * 2)
            keep = Path(d) / "notes.txt.gz"  # not ours: must never be touched
            keep.write_bytes(b"x")
            os.utime(keep, (time.time() - 400 * 86400,) * 2)
            self._run(d, keep_days=14)
            self.assertFalse(old.exists())
            self.assertTrue(keep.exists())
            self.assertEqual(len(list(Path(d).glob("db-*.gz"))), 1)

    def test_unsupported_engine_fails_loudly(self):
        with tempfile.TemporaryDirectory() as d, mock.patch.dict(connection.settings_dict, {"ENGINE": "django.db.backends.mysql"}):
            with self.assertRaises(CommandError):
                self._run(d)

    def test_postgres_without_pg_dump_falls_back_to_json_backup(self):
        """Render has no pg_dump: the backup must still work (portable JSON data file)."""
        from .helpers import make_tenant
        make_tenant("alpha")
        with tempfile.TemporaryDirectory() as d, \
                mock.patch.dict(connection.settings_dict, {"ENGINE": "django.db.backends.postgresql"}), \
                mock.patch("shutil.which", return_value=None):
            self._run(d)
            files = list(Path(d).glob("db-*.json.gz"))
            self.assertEqual(len(files), 1)
            rows = json.loads(gzip.open(files[0]).read())
            self.assertTrue(any(r["model"] == "auth.user" for r in rows))
            self.assertFalse(any(r["model"] in ("contenttypes.contenttype", "auth.permission", "sessions.session") for r in rows))

    def test_json_backup_round_trip_restores_data(self):
        from django.contrib.auth.models import User
        from .helpers import make_tenant
        make_tenant("alpha")
        with tempfile.TemporaryDirectory() as d, mock.patch.dict(os.environ, {"BACKUP_FORMAT": "json"}):
            # sqlite keeps its native format unless told otherwise; call the writer directly
            from accounts import json_backup
            f = Path(d) / "x.json"
            json_backup.write_backup(f)
            self.assertTrue(json_backup.looks_like_backup(f))
            User.objects.all().delete()
            self.assertEqual(User.objects.count(), 0)
            json_backup.restore(f)
            self.assertEqual(User.objects.filter(username__icontains="alpha").count(), 1)

    def test_json_validation_rejects_other_files(self):
        from accounts import json_backup
        with tempfile.TemporaryDirectory() as d:
            bad = Path(d) / "bad.json"
            bad.write_text('{"not": "a fixture"}')
            self.assertFalse(json_backup.looks_like_backup(bad))
            bad.write_text("nonsense")
            self.assertFalse(json_backup.looks_like_backup(bad))

    def test_restore_command_accepts_json_backup(self):
        from django.contrib.auth.models import User
        from .helpers import make_tenant
        make_tenant("alpha")
        with tempfile.TemporaryDirectory() as d:
            from accounts import json_backup
            raw = Path(d) / "db-20260101-000000.json"
            json_backup.write_backup(raw)
            gz = Path(d) / "db-20260101-000000.json.gz"
            gz.write_bytes(gzip.compress(raw.read_bytes()))
            User.objects.all().delete()
            call_command("restore_database", str(gz), yes=True, no_snapshot=True, backup_dir=d)
            self.assertEqual(User.objects.filter(username__icontains="alpha").count(), 1)


class BackupEmailTests(TransactionTestCase):
    """Email must be best effort: offline / misconfigured never raises."""

    def setUp(self):
        if "sqlite" not in connection.settings_dict["ENGINE"]:
            self.skipTest("sqlite only")

    def _backup(self, d, **kw):
        call_command("backup_database", output_dir=d, **kw)

    def test_offline_leaves_email_pending_without_error(self):
        from django.test import override_settings
        with tempfile.TemporaryDirectory() as d, override_settings(EMAIL_HOST="smtp.invalid", EMAIL_PORT=587), \
                mock.patch("accounts.backup_mail.smtp_reachable", return_value=False):
            self._backup(d, email="boss@example.com")  # must not raise
            self.assertEqual(len(list(Path(d).glob("db-*.gz"))), 1)
            self.assertEqual(len(list((Path(d) / "outbox").glob("*.json"))), 1)

    def test_unconfigured_email_stays_pending(self):
        from django.test import override_settings
        with tempfile.TemporaryDirectory() as d, override_settings(EMAIL_HOST=""):
            self._backup(d, email="boss@example.com")
            self.assertEqual(len(list((Path(d) / "outbox").glob("*.json"))), 1)

    def test_delivers_when_online_and_clears_outbox(self):
        from django.core import mail
        from django.test import override_settings
        with tempfile.TemporaryDirectory() as d, override_settings(
                EMAIL_HOST="smtp.example.com", EMAIL_BACKEND="django.core.mail.backends.locmem.EmailBackend"), \
                mock.patch("accounts.backup_mail.smtp_reachable", return_value=True):
            self._backup(d, email="a@example.com; b@example.com")
            self.assertEqual(len(mail.outbox), 1)
            self.assertEqual(mail.outbox[0].to, ["a@example.com", "b@example.com"])
            self.assertEqual(len(mail.outbox[0].attachments), 1)
            self.assertEqual(list((Path(d) / "outbox").glob("*.json")), [])

    def test_smtp_error_keeps_item_pending(self):
        import smtplib
        from django.test import override_settings
        with tempfile.TemporaryDirectory() as d, override_settings(EMAIL_HOST="smtp.example.com"), \
                mock.patch("accounts.backup_mail.smtp_reachable", return_value=True), \
                mock.patch("django.core.mail.EmailMessage.send", side_effect=smtplib.SMTPAuthenticationError(535, b"bad")):
            self._backup(d, email="a@example.com")
            items = list((Path(d) / "outbox").glob("*.json"))
            self.assertEqual(len(items), 1)
            self.assertIn("SMTPAuthenticationError", items[0].read_text())

    def test_pending_is_sent_later_and_older_ones_superseded(self):
        from django.core import mail
        from django.test import override_settings
        with tempfile.TemporaryDirectory() as d:
            with override_settings(EMAIL_HOST="smtp.example.com"), \
                    mock.patch("accounts.backup_mail.smtp_reachable", return_value=False):
                self._backup(d, email="a@example.com")
                time.sleep(1.1)
                self._backup(d, email="a@example.com")
                # the older pending item is superseded by the newer backup
                pending = list((Path(d) / "outbox").glob("*.json"))
                self.assertEqual(len(pending), 1)
                self.assertEqual(len(list(Path(d).glob("db-*.gz"))), 2)
            with override_settings(EMAIL_HOST="smtp.example.com", EMAIL_BACKEND="django.core.mail.backends.locmem.EmailBackend"), \
                    mock.patch("accounts.backup_mail.smtp_reachable", return_value=True):
                call_command("backup_database", output_dir=d, flush_outbox=True)
                self.assertEqual(len(mail.outbox), 1)
                self.assertEqual(list((Path(d) / "outbox").glob("*.json")), [])

    def test_encryption_roundtrip_and_oversize_not_attached(self):
        from cryptography.fernet import Fernet
        from django.core import mail
        from django.test import override_settings
        key = Fernet.generate_key().decode()
        with tempfile.TemporaryDirectory() as d, override_settings(
                EMAIL_HOST="smtp.example.com", EMAIL_BACKEND="django.core.mail.backends.locmem.EmailBackend"), \
                mock.patch("accounts.backup_mail.smtp_reachable", return_value=True), \
                mock.patch.dict(os.environ, {"BACKUP_ENCRYPTION_KEY": key}):
            self._backup(d, email="a@example.com")
            name, data, _ = mail.outbox[0].attachments[0]
            self.assertTrue(name.endswith(".enc"))
            enc = Path(d) / name
            enc.write_bytes(data)
            call_command("backup_database", decrypt=str(enc))
            plain = gzip.decompress((Path(d) / name[:-4]).read_bytes())
            self.assertTrue(plain.startswith(b"SQLite format 3"))
        with tempfile.TemporaryDirectory() as d, override_settings(
                EMAIL_HOST="smtp.example.com", EMAIL_BACKEND="django.core.mail.backends.locmem.EmailBackend"), \
                mock.patch("accounts.backup_mail.smtp_reachable", return_value=True), \
                mock.patch.dict(os.environ, {"BACKUP_EMAIL_MAX_MB": "0"}):
            mail.outbox.clear()
            self._backup(d, email="a@example.com")
            self.assertEqual(mail.outbox[0].attachments, [])
            self.assertIn("NOT attached", mail.outbox[0].body)


class SchedulerTests(TransactionTestCase):
    HHMM = (2, 0)

    @staticmethod
    def ts(y, mo, d, h, mi):
        from datetime import datetime
        return datetime(y, mo, d, h, mi).timestamp()

    def test_due_logic(self):
        from accounts.backup_scheduler import is_due
        ts = self.ts
        # never backed up -> due as soon as the app is running
        self.assertTrue(is_due({}, ts(2026, 5, 10, 10, 0), self.HHMM))
        # backed up after today's 02:00 slot -> not due
        self.assertFalse(is_due({"last_success_at": ts(2026, 5, 10, 2, 1)}, ts(2026, 5, 10, 23, 0), self.HHMM))
        # before today's slot, yesterday's backup was after yesterday's slot -> not due
        self.assertFalse(is_due({"last_success_at": ts(2026, 5, 9, 2, 5)}, ts(2026, 5, 10, 1, 30), self.HHMM))
        # slot passed and last backup is older -> due (also catch-up after downtime)
        self.assertTrue(is_due({"last_success_at": ts(2026, 5, 9, 2, 5)}, ts(2026, 5, 10, 2, 0), self.HHMM))
        self.assertTrue(is_due({"last_success_at": ts(2026, 5, 1, 2, 5)}, ts(2026, 5, 10, 15, 0), self.HHMM))
        # failed 10 minutes ago for this slot -> wait; after 30 minutes -> retry
        failed = {"last_success_at": ts(2026, 5, 9, 2, 5), "last_attempt_at": ts(2026, 5, 10, 2, 0), "last_error": "x"}
        self.assertFalse(is_due(failed, ts(2026, 5, 10, 2, 10), self.HHMM))
        self.assertTrue(is_due(failed, ts(2026, 5, 10, 2, 31), self.HHMM))

    def test_parse_time_falls_back_on_garbage(self):
        from accounts.backup_scheduler import parse_time
        self.assertEqual(parse_time("03:30"), (3, 30))
        self.assertEqual(parse_time("25:99"), (2, 0))
        self.assertEqual(parse_time("nonsense"), (2, 0))

    def test_tick_runs_one_real_backup_then_is_idle(self):
        from accounts import backup_scheduler
        if "sqlite" not in connection.settings_dict["ENGINE"]:
            self.skipTest("sqlite only")
        with tempfile.TemporaryDirectory() as d:
            now = self.ts(2026, 5, 10, 3, 0)
            self.assertEqual(backup_scheduler.tick(d, now_ts=now, hhmm=self.HHMM), "backup")
            self.assertEqual(len(list(Path(d).glob("db-*.gz"))), 1)
            # status stores real wall-clock time; emulate "just ran" for the same slot
            from accounts import backup_service
            backup_service.write_status(d, last_success_at=now + 5)
            self.assertIsNone(backup_scheduler.tick(d, now_ts=now + 60, hhmm=self.HHMM))

    def test_not_started_for_tests_or_management_commands(self):
        from accounts import backup_scheduler
        self.assertFalse(backup_scheduler.start())

    def test_lock_prevents_parallel_runs_and_recovers_from_stale_lock(self):
        from accounts import backup_service as bs
        with tempfile.TemporaryDirectory() as d:
            with bs.backup_lock(d) as first:
                self.assertTrue(first)
                with bs.backup_lock(d) as second:
                    self.assertFalse(second)
            with bs.backup_lock(d) as again:
                self.assertTrue(again)
            lock = Path(d) / bs.LOCK_FILE
            lock.write_text("123")
            os.utime(lock, (time.time() - 3600,) * 2)
            with bs.backup_lock(d) as stale:
                self.assertTrue(stale)
