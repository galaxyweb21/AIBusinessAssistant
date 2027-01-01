"""Idle sign-out, sign out of all devices, deactivated staff, password length."""
import time

from django.contrib.auth.models import User
from django.contrib.sessions.models import Session
from django.test import Client, TestCase, override_settings
from django.urls import reverse

from accounts.models import AuditLog, StaffProfile
from accounts import idle

from .helpers import PASSWORD, make_tenant
from .test_rbac import add_staff


def age_session(client, seconds):
    s = client.session
    s[idle.SESSION_KEY] = int(time.time()) - seconds
    s.save()


@override_settings(SESSION_IDLE_TIMEOUT_MINUTES=10)
class IdleTimeoutTests(TestCase):
    def setUp(self):
        self.user, self.business = make_tenant("idle")
        self.client.login(username=self.user.username, password=PASSWORD)
        self.client.get(reverse("sales"))                       # first request stamps the session

    def test_active_users_stay_signed_in(self):
        age_session(self.client, 5 * 60)
        self.assertEqual(self.client.get(reverse("sales")).status_code, 200)
        self.assertLess(int(time.time()) - self.client.session[idle.SESSION_KEY], 5)         # and the clock restarted

    def test_idle_page_request_goes_to_sign_in_and_returns_afterwards(self):
        age_session(self.client, 11 * 60)
        resp = self.client.get(reverse("sales"))
        self.assertEqual(resp.status_code, 302)
        self.assertTrue(resp["Location"].startswith(reverse("user-login")))
        self.assertIn("next=", resp["Location"])
        self.assertEqual(self.client.get(reverse("sales")).status_code, 302)                 # really signed out
        self.assertTrue(AuditLog.objects.filter(user=self.user, action="Session Timed Out").exists())

    def test_idle_api_request_gets_401_json(self):
        age_session(self.client, 11 * 60)
        resp = self.client.get("/api/sales-chart/", HTTP_ACCEPT="application/json")
        self.assertEqual(resp.status_code, 401)
        self.assertIn("login_url", resp.json())

    def test_keepalive_renews_and_reports_expiry(self):
        age_session(self.client, 9 * 60)
        self.assertEqual(self.client.get(reverse("keepalive")).status_code, 204)
        self.assertLess(int(time.time()) - self.client.session[idle.SESSION_KEY], 5)
        age_session(self.client, 11 * 60)
        self.assertEqual(self.client.get(reverse("keepalive"), HTTP_ACCEPT="application/json").status_code, 401)
        self.assertEqual(Client().get(reverse("keepalive")).status_code, 401)

    def test_page_tells_the_browser_the_limit(self):
        html = self.client.get(reverse("sales")).content.decode()
        self.assertIn('data-idle-minutes="10.0"', html)
        self.assertIn(reverse("keepalive"), html)

    @override_settings(SESSION_IDLE_TIMEOUT_MINUTES=0)
    def test_zero_turns_it_off(self):
        age_session(self.client, 30 * 24 * 3600)
        self.assertEqual(self.client.get(reverse("sales")).status_code, 200)
        self.assertNotIn("data-idle-minutes", self.client.get(reverse("sales")).content.decode())

    def test_sessions_from_before_the_upgrade_are_not_kicked_out(self):
        s = self.client.session
        s.pop(idle.SESSION_KEY, None)
        s.save()
        self.assertEqual(self.client.get(reverse("sales")).status_code, 200)


class SignOutEverywhereTests(TestCase):
    def setUp(self):
        self.user, self.business = make_tenant("multi")
        self.other, _ = make_tenant("bystander")
        self.laptop, self.phone, self.bystander = Client(), Client(), Client()
        for c, u in ((self.laptop, self.user), (self.phone, self.user), (self.bystander, self.other)):
            c.login(username=u.username, password=PASSWORD)

    def test_ends_every_session_of_that_user_only(self):
        self.assertEqual(self.phone.get(reverse("sales")).status_code, 200)
        resp = self.laptop.post(reverse("end_all_sessions"))
        self.assertRedirects(resp, reverse("user-login"), fetch_redirect_response=False)
        self.assertEqual(self.laptop.get(reverse("sales")).status_code, 302)
        self.assertEqual(self.phone.get(reverse("sales")).status_code, 302)
        self.assertEqual(self.bystander.get(reverse("sales")).status_code, 200)
        self.assertTrue(AuditLog.objects.filter(user=self.user, action="Signed Out Everywhere").exists())

    def test_needs_post(self):
        self.assertEqual(self.laptop.get(reverse("end_all_sessions")).status_code, 405)
        self.assertEqual(self.laptop.get(reverse("sales")).status_code, 200)

    def test_menu_has_the_button(self):
        self.assertContains(self.laptop.get(reverse("sales")), "Sign out of all devices")


class DeactivatedStaffTests(TestCase):
    def test_deactivating_signs_the_person_out_everywhere(self):
        boss, business = make_tenant("boss")
        cashier = add_staff(business, "Cashier", "till9")
        till = Client()
        till.login(username="till9", password=PASSWORD)
        self.assertEqual(till.get(reverse("sales")).status_code, 200)
        self.client.login(username=boss.username, password=PASSWORD)
        profile = StaffProfile.objects.get(staff=cashier)
        self.client.post(reverse("deactivate_staff", args=[profile.pk]))
        self.assertEqual(till.get(reverse("sales")).status_code, 302)
        self.assertFalse(Session.objects.filter(session_key=till.session.session_key).exists())


class PasswordLengthTests(TestCase):
    def test_ten_characters_minimum(self):
        from django.contrib.auth.password_validation import validate_password
        from django.core.exceptions import ValidationError
        with self.assertRaises(ValidationError):
            validate_password("Abcd1234")
        validate_password("correct-horse-battery")
