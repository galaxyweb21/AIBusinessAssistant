import os
import tempfile
from pathlib import Path
from unittest import mock

from django.contrib.auth.models import User
from django.test import TransactionTestCase
from django.urls import reverse

from accounts.models import AuditLog

from .helpers import PASSWORD, make_tenant


class BackupPageTests(TransactionTestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        patcher = mock.patch.dict(os.environ, {"BACKUP_DIR": self.tmp.name, "BACKUP_EMAIL_TO": ""})
        patcher.start()
        self.addCleanup(patcher.stop)
        self.owner, _ = make_tenant("shop")  # tenant Admin, NOT a superuser
        self.root = User.objects.create_superuser("root", "root@example.com", PASSWORD)

    def login(self, user):
        self.client.login(username=user.username, password=PASSWORD)

    def test_anonymous_is_sent_to_login(self):
        for name in ("backup_status",):
            self.assertEqual(self.client.get(reverse(name)).status_code, 302)

    def test_tenant_admin_cannot_see_run_or_download_backups(self):
        # backups hold every tenant's data: tenant admins must never reach them
        self.login(self.owner)
        self.assertEqual(self.client.get(reverse("backup_status")).status_code, 403)
        self.assertEqual(self.client.post(reverse("backup_run")).status_code, 403)
        self.assertEqual(self.client.get(reverse("backup_download", args=["db-x.sqlite3.gz"])).status_code, 403)
        self.assertEqual(list(Path(self.tmp.name).glob("db-*.gz")), [])

    def test_sidebar_entry_only_for_superuser(self):
        self.login(self.owner)
        self.assertNotContains(self.client.get(reverse("index")), reverse("backup_status"))

    def test_superuser_page_run_and_download(self):
        self.login(self.root)
        page = self.client.get(reverse("backup_status"))
        self.assertContains(page, "No backup yet")
        response = self.client.post(reverse("backup_run"), follow=True)
        self.assertContains(response, "Backup created")
        self.assertContains(response, "Healthy")
        files = list(Path(self.tmp.name).glob("db-*.gz"))
        self.assertEqual(len(files), 1)
        download = self.client.get(reverse("backup_download", args=[files[0].name]))
        self.assertEqual(download.status_code, 200)
        self.assertIn("attachment", download["Content-Disposition"])
        self.assertEqual(b"".join(download.streaming_content)[:2], b"\x1f\x8b")  # gzip magic
        self.assertTrue(AuditLog.objects.filter(user=self.root, action="backup_download").exists())
        self.assertTrue(AuditLog.objects.filter(user=self.root, action="backup_run").exists())

    def test_run_requires_post(self):
        self.login(self.root)
        self.assertEqual(self.client.get(reverse("backup_run")).status_code, 405)

    def test_download_rejects_path_traversal_and_foreign_files(self):
        self.login(self.root)
        (Path(self.tmp.name) / "notes.txt").write_text("secret")
        for name in ("..%2F..%2Fetc%2Fpasswd", "notes.txt", "db-..%2Fx.gz", "db-missing.sqlite3.gz"):
            self.assertEqual(self.client.get(f"/accounts/backups/download/{name}/").status_code, 404, name)

    def test_failed_backup_is_reported_not_raised(self):
        self.login(self.root)
        with mock.patch("accounts.backup_service.create_backup", side_effect=Exception("disk full")):
            response = self.client.post(reverse("backup_run"), follow=True)
        self.assertContains(response, "disk full")
        self.assertContains(response, "Last backup failed")

    def test_pending_email_is_listed_and_retry_is_graceful_offline(self):
        self.login(self.root)
        with mock.patch.dict(os.environ, {"BACKUP_EMAIL_TO": "boss@example.com"}), \
                mock.patch("accounts.backup_mail.smtp_reachable", return_value=False), \
                self.settings(EMAIL_HOST="smtp.example.com"):
            self.client.post(reverse("backup_run"))
            page = self.client.get(reverse("backup_status"))
            self.assertContains(page, "Waiting to be emailed")
            self.assertContains(page, "boss@example.com")
            retry = self.client.post(reverse("backup_retry_email"), follow=True)
            self.assertContains(retry, "Still waiting")
