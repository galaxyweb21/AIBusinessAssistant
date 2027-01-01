import gzip
import os
import sqlite3
import tempfile
from io import StringIO
from pathlib import Path
from unittest import mock

from django.contrib.auth.models import User
from django.core.management import call_command
from django.core.management.base import CommandError
from django.db import connection
from django.test import TransactionTestCase

from .helpers import make_tenant


class RestoreCommandTests(TransactionTestCase):
    def setUp(self):
        if "sqlite" not in connection.settings_dict["ENGINE"]:
            self.skipTest("sqlite only")
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.dir = self.tmp.name

    def _backup(self):
        call_command("backup_database", output_dir=self.dir)
        return sorted(Path(self.dir).glob("db-2*.gz"))[-1]

    def _restore(self, *args, **kw):
        out = StringIO()
        call_command("restore_database", *args, backup_dir=self.dir, stdout=out, **kw)
        return out.getvalue()

    def test_restore_rolls_data_back_and_takes_a_snapshot(self):
        make_tenant("keep")
        backup = self._backup()
        make_tenant("later")  # data created after the backup
        self.assertEqual(User.objects.count(), 2)
        out = self._restore(str(backup), yes=True)
        self.assertIn("Restore complete", out)
        self.assertEqual(list(User.objects.values_list("username", flat=True)), ["keep-owner"])
        snaps = list(Path(self.dir).glob("db-pre-restore-*.gz"))
        self.assertEqual(len(snaps), 1)
        # the snapshot contains the "later" data, so the restore itself is undoable
        raw = Path(self.dir) / "snap.sqlite3"
        raw.write_bytes(gzip.decompress(snaps[0].read_bytes()))
        con = sqlite3.connect(raw)
        self.assertEqual(con.execute("select count(*) from auth_user").fetchone()[0], 2)
        con.close()

    def test_latest_ignores_pre_restore_snapshots(self):
        make_tenant("one")
        self._backup()
        make_tenant("two")
        self._restore("--latest", yes=True)
        # a second restore with --latest must still use the real backup, not the snapshot
        self._restore(latest=True, yes=True)
        self.assertEqual(User.objects.count(), 1)

    def test_confirmation_is_required(self):
        make_tenant("keep")
        backup = self._backup()
        make_tenant("later")
        with mock.patch("builtins.input", return_value="no"), self.assertRaises(CommandError):
            self._restore(str(backup))
        self.assertEqual(User.objects.count(), 2)  # untouched
        self.assertEqual(list(Path(self.dir).glob("db-pre-restore-*")), [])

    def test_garbage_and_foreign_files_are_rejected_without_changes(self):
        make_tenant("keep")
        bad = Path(self.dir) / "db-bad.sqlite3.gz"
        bad.write_bytes(b"not gzip")
        with self.assertRaises(CommandError):
            self._restore(str(bad), yes=True)
        foreign = Path(self.dir) / "db-foreign.sqlite3.gz"
        con_path = Path(self.dir) / "f.sqlite3"
        con = sqlite3.connect(con_path)
        con.execute("create table x(a)")
        con.commit()
        con.close()
        foreign.write_bytes(gzip.compress(con_path.read_bytes()))
        with self.assertRaisesMessage(CommandError, "not a backup of this application"):
            self._restore(str(foreign), yes=True)
        self.assertEqual(User.objects.count(), 1)

    def test_encrypted_backup_restores_with_key(self):
        from cryptography.fernet import Fernet
        key = Fernet.generate_key().decode()
        make_tenant("keep")
        backup = self._backup()
        enc = Path(self.dir) / (backup.name + ".enc")
        enc.write_bytes(Fernet(key.encode()).encrypt(backup.read_bytes()))
        make_tenant("later")
        with self.assertRaisesMessage(CommandError, "BACKUP_ENCRYPTION_KEY"):
            self._restore(str(enc), yes=True)
        with mock.patch.dict(os.environ, {"BACKUP_ENCRYPTION_KEY": key}):
            self._restore(str(enc), yes=True)
        self.assertEqual(User.objects.count(), 1)
