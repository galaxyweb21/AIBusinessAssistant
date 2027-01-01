"""Health check, request IDs, login throttling, settings sanity."""
import os
from unittest import mock

from django.conf import settings

from django.core.cache import cache
from django.test import SimpleTestCase, TestCase, override_settings
from django.urls import reverse

from .helpers import PASSWORD, make_tenant


class HealthCheckTests(TestCase):
    def test_healthz_ok_without_auth(self):
        response = self.client.get(reverse("healthz"))
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json(), {"status": "ok"})

    def test_healthz_503_when_database_down(self):
        with mock.patch("AIBusinessAssistant.health.connection.cursor", side_effect=Exception("db down")):
            response = self.client.get(reverse("healthz"))
        self.assertEqual(response.status_code, 503)
        self.assertEqual(response.json(), {"status": "unavailable"})

    def test_healthz_works_without_trailing_slash(self):
        response = self.client.get("/healthz")
        self.assertEqual(response.status_code, 200)

    def test_healthz_rejects_post(self):
        self.assertEqual(self.client.post(reverse("healthz")).status_code, 405)


class RequestIDTests(TestCase):
    def test_request_id_generated(self):
        response = self.client.get(reverse("healthz"))
        self.assertRegex(response["X-Request-ID"], r"^[0-9a-f]{32}$")

    def test_valid_inbound_request_id_is_echoed(self):
        response = self.client.get(reverse("healthz"), HTTP_X_REQUEST_ID="trace-abc-12345")
        self.assertEqual(response["X-Request-ID"], "trace-abc-12345")

    def test_malicious_inbound_request_id_replaced(self):
        response = self.client.get(reverse("healthz"), HTTP_X_REQUEST_ID="bad id\r\nInjected: 1")
        self.assertRegex(response["X-Request-ID"], r"^[0-9a-f]{32}$")


@override_settings(LOGIN_MAX_FAILURES=3, LOGIN_FAILURE_WINDOW_SECONDS=60)
class LoginThrottleTests(TestCase):
    def setUp(self):
        cache.clear()
        self.user, _ = make_tenant("alpha")
        self.url = reverse("user-login")

    def _login(self, username, password):
        return self.client.post(self.url, {"username": username, "password": password})

    def test_normal_login_still_works(self):
        response = self._login(self.user.username, PASSWORD)
        self.assertEqual(response.status_code, 302)

    def test_lockout_after_repeated_failures(self):
        for _ in range(3):
            self.assertEqual(self._login(self.user.username, "wrong").status_code, 200)
        locked = self._login(self.user.username, "wrong")
        self.assertEqual(locked.status_code, 429)

    def test_correct_password_not_honoured_while_locked(self):
        for _ in range(3):
            self._login(self.user.username, "wrong")
        self.assertEqual(self._login(self.user.username, PASSWORD).status_code, 429)
        self.assertNotIn("_auth_user_id", self.client.session)

    def test_success_resets_counter(self):
        for _ in range(2):
            self._login(self.user.username, "wrong")
        self.assertEqual(self._login(self.user.username, PASSWORD).status_code, 302)
        self.client.logout()
        for _ in range(2):
            self.assertEqual(self._login(self.user.username, "wrong").status_code, 200)

    def test_other_usernames_unaffected(self):
        other, _ = make_tenant("beta")
        for _ in range(3):
            self._login(self.user.username, "wrong")
        self.assertEqual(self._login(other.username, PASSWORD).status_code, 302)

    @override_settings(LOGIN_MAX_FAILURES=0)
    def test_can_be_disabled(self):
        for _ in range(10):
            self.assertEqual(self._login(self.user.username, "wrong").status_code, 200)


class SettingsSanityTests(TestCase):
    def test_cookie_hardening(self):
        from django.conf import settings
        self.assertTrue(settings.SESSION_COOKIE_HTTPONLY)
        self.assertEqual(settings.SESSION_COOKIE_SAMESITE, "Lax")
        self.assertEqual(settings.X_FRAME_OPTIONS, "DENY")


class PdfDependencySmokeTest(TestCase):
    """xhtml2pdf backs receipts/reports; catch dependency breakage early."""

    def test_pdf_renders(self):
        import io
        from xhtml2pdf import pisa
        buffer = io.BytesIO()
        status = pisa.CreatePDF("<html><body><h1>Receipt</h1><table><tr><td>1</td></tr></table></body></html>", dest=buffer)
        self.assertFalse(status.err)
        self.assertTrue(buffer.getvalue().startswith(b"%PDF"))

    def test_sales_report_pdf_for_empty_business(self):
        from django.urls import reverse
        from .helpers import PASSWORD, make_tenant
        user, _ = make_tenant("pdf")
        self.client.login(username=user.username, password=PASSWORD)
        response = self.client.get(reverse("sales_report_pdf"))
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response["Content-Type"], "application/pdf")


class StorageSettingsTests(TestCase):
    def test_uploads_default_to_local_disk_without_bucket(self):
        from django.conf import settings
        self.assertEqual(settings.STORAGES["default"]["BACKEND"], "django.core.files.storage.FileSystemStorage")

    def test_static_storage_is_hashed_and_forgiving(self):
        from AIBusinessAssistant.storage import ForgivingManifestStaticFilesStorage as S
        from django.conf import settings
        self.assertEqual(settings.STORAGES["staticfiles"]["BACKEND"], "AIBusinessAssistant.storage.ForgivingManifestStaticFilesStorage")
        storage = S()
        # No manifest / file in this test environment: must not raise.
        self.assertEqual(storage.stored_name("css/definitely-missing.css"), "css/definitely-missing.css")

    def test_default_business_logo_resolves(self):
        response = self.client.get("/media/business/No-Picture.png")
        self.assertEqual(response.status_code, 302)
        self.assertIn("img/no-picture", response["Location"])


class DevServerHttpsTests(SimpleTestCase):
    """runserver speaks plain HTTP only: HTTPS enforcement must not apply to it, but must to production."""

    CODE = ("import sys,os;sys.argv={argv!r};os.environ['DJANGO_SETTINGS_MODULE']='AIBusinessAssistant.settings';"
            "from django.conf import settings as s;print(s.SECURE_SSL_REDIRECT,s.SECURE_HSTS_SECONDS,s.SESSION_COOKIE_SECURE)")

    def _settings_for(self, argv):
        import subprocess
        import sys
        env = {**os.environ, "DEBUG": "False", "SECRET_KEY": "x" * 50, "DATABASE_URL": "sqlite:////tmp/x.db",
               "DATABASE_SSL_REQUIRE": "False", "SECURE_SSL_REDIRECT": "True"}
        out = subprocess.run([sys.executable, "-c", self.CODE.format(argv=argv)], env=env,
                             capture_output=True, text=True, cwd=str(settings.BASE_DIR))
        return out.stdout.strip().splitlines()[-1]

    def test_runserver_is_plain_http_even_with_debug_false(self):
        self.assertEqual(self._settings_for(["manage.py", "runserver"]), "False 0 False")

    def test_production_keeps_https_enforcement(self):
        self.assertEqual(self._settings_for(["gunicorn"]), "True 31536000 True")
