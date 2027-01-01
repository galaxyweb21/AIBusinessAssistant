"""Two-factor sign-in (authenticator app)."""
import base64
import re
import time

from django.core.cache import cache
from django.test import TestCase, override_settings
from django.urls import reverse

from accounts import twofactor as tf
from accounts.models import AuditLog, TwoFactor

from .helpers import PASSWORD, make_tenant


class TotpMathTests(TestCase):
    # RFC 6238 appendix B, SHA-1 secret "12345678901234567890", 8 digits there; we use the last 6 of the same value
    SECRET = base64.b32encode(b"12345678901234567890").decode()

    def test_matches_rfc_6238_vectors(self):
        for at, expected in [(59, "287082"), (1111111109, "081804"), (1111111111, "050471"), (1234567890, "005924"), (2000000000, "279037")]:
            self.assertEqual(tf.totp(self.SECRET, at), expected)

    def test_replay_and_drift(self):
        now = 1_700_000_000
        code = tf.totp(self.SECRET, now)
        step = tf.check_code(self.SECRET, code, 0, at=now)
        self.assertEqual(step, now // 30)
        self.assertIsNone(tf.check_code(self.SECRET, code, step, at=now), "a code works only once")
        self.assertIsNotNone(tf.check_code(self.SECRET, tf.totp(self.SECRET, now - 30), 0, at=now), "one step of clock drift is fine")
        self.assertIsNone(tf.check_code(self.SECRET, tf.totp(self.SECRET, now - 120), 0, at=now))
        self.assertIsNone(tf.check_code(self.SECRET, "12345", 0, at=now))
        self.assertIsNone(tf.check_code(self.SECRET, "", 0, at=now))

    def test_secret_is_stored_encrypted(self):
        s = tf.new_secret()
        self.assertNotIn(s, tf.encrypt(s))
        self.assertEqual(tf.decrypt(tf.encrypt(s)), s)


class Base(TestCase):
    def setUp(self):
        cache.clear()
        self.user, self.business = make_tenant("twofa")
        self.client.login(username=self.user.username, password=PASSWORD)

    def enrol(self, client=None):
        c = client or self.client
        page = c.get(reverse("two_factor")).content.decode()
        secret = tf.decrypt(TwoFactor.objects.get(user=self.user).secret_enc)
        self.assertIn(secret[:4], page.replace(" ", ""))
        resp = c.post(reverse("two_factor"), {"code": tf.totp(secret)})
        self.assertContains(resp, "recovery codes")
        codes = re.findall(r"<code>([a-z0-9]{5}-[a-z0-9]{5})</code>", resp.content.decode())
        self.assertEqual(len(codes), 8)
        return secret, codes

    def fresh_login(self):
        self.client.logout()
        self.client.login(username=self.user.username, password=PASSWORD)


class EnrolAndSignInTests(Base):
    def test_users_without_2fa_are_not_affected(self):
        self.assertEqual(self.client.get(reverse("index")).status_code, 200)
        self.assertEqual(self.client.get(reverse("sales")).status_code, 200)

    def test_setup_page_shows_qr_and_key(self):
        page = self.client.get(reverse("two_factor"))
        self.assertContains(page, "Setup key")
        self.assertContains(page, "<svg")                          # segno is installed in the test environment

    def test_wrong_code_does_not_turn_it_on(self):
        self.client.get(reverse("two_factor"))
        resp = self.client.post(reverse("two_factor"), {"code": "000000"})
        self.assertContains(resp, "isn&#x27;t right")
        self.assertFalse(TwoFactor.objects.get(user=self.user).enabled)

    def test_password_alone_is_not_enough_once_enabled(self):
        secret, _ = self.enrol()
        self.assertEqual(self.client.get(reverse("sales")).status_code, 200)       # the enrolling session stays signed in
        self.fresh_login()
        resp = self.client.get(reverse("sales"))
        self.assertEqual(resp.status_code, 302)
        self.assertIn(reverse("two_factor_verify"), resp["Location"])
        api = self.client.get(reverse("sales"), HTTP_ACCEPT="application/json")
        self.assertEqual(api.status_code, 403)
        # the check page itself, static files and log out stay reachable
        self.assertEqual(self.client.get(reverse("two_factor_verify")).status_code, 200)

    def test_correct_code_lets_you_in_and_goes_back_to_where_you_were(self):
        secret, _ = self.enrol()
        # move the clock for the stored step so the next code is a new one
        TwoFactor.objects.filter(user=self.user).update(last_step=0)
        self.fresh_login()
        wanted = reverse("sales")
        resp = self.client.get(wanted)
        resp = self.client.post(resp["Location"], {"code": tf.totp(secret, time.time() + 30)})   # next step: the enrol code is used up
        self.assertRedirects(resp, wanted, fetch_redirect_response=False)
        self.assertEqual(self.client.get(wanted).status_code, 200)

    def test_open_redirect_is_refused(self):
        secret, _ = self.enrol()
        TwoFactor.objects.filter(user=self.user).update(last_step=0)
        self.fresh_login()
        resp = self.client.post(reverse("two_factor_verify") + "?next=https://evil.example/", {"code": tf.totp(secret, time.time() + 30)})
        self.assertNotIn("evil.example", resp["Location"])

    def test_a_used_code_cannot_be_used_again(self):
        secret, _ = self.enrol()                    # the enrol code is now burned
        self.fresh_login()
        resp = self.client.post(reverse("two_factor_verify"), {"code": tf.totp(secret)})
        self.assertContains(resp, "isn&#x27;t right")
        self.assertEqual(self.client.get(reverse("sales")).status_code, 302)

    def test_wrong_codes_lock_the_user_out_for_a_while(self):
        secret, _ = self.enrol()
        self.fresh_login()
        for _ in range(5):
            self.client.post(reverse("two_factor_verify"), {"code": "111111"})
        TwoFactor.objects.filter(user=self.user).update(last_step=0)
        resp = self.client.post(reverse("two_factor_verify"), {"code": tf.totp(secret, time.time() + 30)})   # even a right code
        self.assertContains(resp, "Too many")
        self.assertEqual(self.client.get(reverse("sales")).status_code, 302)
        self.assertTrue(AuditLog.objects.filter(user=self.user, action="2FA Failed").exists())


class RecoveryAndDisableTests(Base):
    def test_recovery_code_works_once(self):
        secret, codes = self.enrol()
        self.fresh_login()
        resp = self.client.post(reverse("two_factor_verify"), {"code": codes[0]})
        self.assertEqual(resp.status_code, 302)
        self.assertEqual(self.client.get(reverse("sales")).status_code, 200)
        self.assertEqual(len(TwoFactor.objects.get(user=self.user).recovery_hashes), 7)
        self.fresh_login()
        resp = self.client.post(reverse("two_factor_verify"), {"code": codes[0]})
        self.assertContains(resp, "isn&#x27;t right")
        self.assertTrue(AuditLog.objects.filter(user=self.user, action="2FA Recovery Code Used").exists())

    def test_new_recovery_codes_replace_the_old(self):
        secret, old = self.enrol()
        TwoFactor.objects.filter(user=self.user).update(last_step=0)
        resp = self.client.post(reverse("two_factor_recovery"), {"code": tf.totp(secret, time.time() + 30)})
        new = re.findall(r"<code>([a-z0-9]{5}-[a-z0-9]{5})</code>", resp.content.decode())
        self.assertEqual(len(new), 8)
        self.assertFalse(set(new) & set(old))
        self.fresh_login()
        self.assertContains(self.client.post(reverse("two_factor_verify"), {"code": old[0]}), "isn&#x27;t right")

    def test_turning_off_needs_password_and_code(self):
        secret, _ = self.enrol()
        TwoFactor.objects.filter(user=self.user).update(last_step=0)
        self.client.post(reverse("two_factor_disable"), {"password": "wrong", "code": tf.totp(secret, time.time() + 30)})
        self.assertTrue(TwoFactor.objects.filter(user=self.user).exists())
        TwoFactor.objects.filter(user=self.user).update(last_step=0)
        self.client.post(reverse("two_factor_disable"), {"password": PASSWORD, "code": tf.totp(secret, time.time() + 30)})
        self.assertFalse(TwoFactor.objects.filter(user=self.user).exists())
        self.fresh_login()
        self.assertEqual(self.client.get(reverse("sales")).status_code, 200)

    def test_reset_command_removes_it(self):
        from django.core.management import call_command
        self.enrol()
        call_command("reset_2fa", self.user.username)
        self.assertFalse(TwoFactor.objects.filter(user=self.user).exists())
        self.fresh_login()
        self.assertEqual(self.client.get(reverse("sales")).status_code, 200)


@override_settings(TWO_FACTOR_REQUIRED_ROLES="Admin")
class RequiredRoleTests(Base):
    def test_required_role_must_enrol_before_using_the_app(self):
        self.fresh_login()
        resp = self.client.get(reverse("sales"))
        self.assertEqual(resp.status_code, 302)
        self.assertIn(reverse("two_factor"), resp["Location"])
        self.assertContains(self.client.get(reverse("two_factor")), "needs two-factor")
        self.enrol()
        self.assertEqual(self.client.get(reverse("sales")).status_code, 200)

    def test_required_role_cannot_turn_it_off(self):
        secret, _ = self.enrol()
        TwoFactor.objects.filter(user=self.user).update(last_step=0)
        self.client.post(reverse("two_factor_disable"), {"password": PASSWORD, "code": tf.totp(secret, time.time() + 30)})
        self.assertTrue(TwoFactor.objects.filter(user=self.user).exists())

    def test_other_roles_are_not_forced(self):
        user, _ = make_tenant("cash", role="Cashier")
        self.client.logout()
        self.client.login(username=user.username, password=PASSWORD)
        self.assertEqual(self.client.get(reverse("sales")).status_code, 200)
