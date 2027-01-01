"""Offline till: the app shell files, and replaying a sale that was rung up without internet."""
import json
import uuid
from datetime import timedelta

from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from sales.models import Sale

from .helpers import PASSWORD, make_product, make_tenant


class ShellTests(TestCase):
    def test_service_worker_is_served_from_the_root_with_the_right_urls(self):
        r = self.client.get("/sw.js")
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r["Service-Worker-Allowed"], "/")
        self.assertIn("javascript", r["Content-Type"])
        text = r.content.decode()
        self.assertIn(reverse("sales"), text)
        self.assertNotIn("__POS_URL__", text)
        self.assertIn("no-cache", r["Cache-Control"])

    def test_service_worker_never_touches_posts_or_other_websites(self):
        text = self.client.get("/sw.js").content.decode()
        self.assertIn('req.method !== "GET"', text)
        self.assertIn("url.origin !== self.location.origin", text)

    def test_manifest_makes_the_till_installable(self):
        data = json.loads(self.client.get("/manifest.webmanifest").content)
        self.assertEqual(data["display"], "standalone")
        self.assertEqual(data["start_url"], reverse("sales"))
        self.assertEqual({i["sizes"] for i in data["icons"]}, {"192x192", "512x512"})
        for icon in data["icons"]:
            self.assertEqual(self.client.get(icon["src"]).status_code, 200)

    def test_pages_link_the_manifest(self):
        user, _ = make_tenant("shell")
        self.client.login(username=user.username, password=PASSWORD)
        self.assertIn("manifest.webmanifest", self.client.get(reverse("sales")).content.decode())


class ReplayTests(TestCase):
    def setUp(self):
        self.user, self.business = make_tenant("offl")
        self.client.login(username=self.user.username, password=PASSWORD)
        self.product = make_product(self.business, "Soap", stock=5, price="10.00")

    def replay(self, token=None, qty="2", at=None, **extra):
        data = {"payment_method": "Cash", "amount_paid": "100", "sale_type": "Completed", "charges_mode": "chips",
                "product_id": [str(self.product.pk)], "quantity": [qty], "pos_token": token or uuid.uuid4().hex}
        if at:
            data["offline_at"] = at
        data.update(extra)
        return self.client.post(reverse("sales"), data, headers={"X-Offline-Sync": "1"})

    def test_a_saved_sale_is_recorded_and_answered_in_json(self):
        r = self.replay()
        body = r.json()
        self.assertTrue(body["ok"], body)
        self.assertTrue(body["document"])
        sale = Sale.objects.get()
        self.assertEqual(sale.total, 20)

    def test_sending_the_same_sale_twice_makes_one_sale(self):
        token = uuid.uuid4().hex
        self.assertTrue(self.replay(token).json()["ok"])
        self.assertTrue(self.replay(token).json()["ok"])            # "already done" counts as done
        self.assertEqual(Sale.objects.count(), 1)
        self.product.refresh_from_db()
        self.assertEqual(self.product.stock_quantity, 3)

    def test_the_sale_keeps_the_time_it_was_rung_up(self):
        when = timezone.now() - timedelta(hours=5)
        self.replay(at=when.isoformat())
        self.assertAlmostEqual(Sale.objects.get().created_at.timestamp(), when.timestamp(), delta=2)

    def test_an_absurd_time_is_ignored(self):
        self.replay(at=(timezone.now() - timedelta(days=30)).isoformat())
        self.replay(at=(timezone.now() + timedelta(days=2)).isoformat())
        for sale in Sale.objects.all():
            self.assertLess(abs((timezone.now() - sale.created_at).total_seconds()), 60)

    def test_not_enough_stock_is_reported_and_nothing_is_recorded(self):
        body = self.replay(qty="50").json()
        self.assertFalse(body["ok"])
        self.assertTrue(body["messages"])
        self.assertEqual(Sale.objects.count(), 0)
        self.product.refresh_from_db()
        self.assertEqual(self.product.stock_quantity, 5)

    def test_signed_out_gets_a_401_so_the_sale_stays_saved(self):
        self.client.logout()
        r = self.replay()
        self.assertEqual(r.status_code, 401)
        self.assertTrue(r.json()["auth"])
        self.assertEqual(Sale.objects.count(), 0)

    def test_replay_cannot_reach_another_business(self):
        other_user, other_business = make_tenant("offl2")
        theirs = make_product(other_business, "Theirs", stock=5, price="10.00")
        body = self.replay(product_id=[str(theirs.pk)]).json()
        self.assertFalse(body["ok"])
        self.assertEqual(Sale.objects.count(), 0)

    def test_a_normal_post_still_redirects_like_before(self):
        r = self.client.post(reverse("sales"), {"payment_method": "Cash", "amount_paid": "100", "sale_type": "Completed",
                                                "charges_mode": "chips", "product_id": [str(self.product.pk)], "quantity": ["1"],
                                                "pos_token": uuid.uuid4().hex})
        self.assertEqual(r.status_code, 302)
        self.assertEqual(Sale.objects.count(), 1)


class InstallButtonTests(TestCase):
    def test_every_page_has_the_install_button_and_script(self):
        user, _ = make_tenant("inst")
        self.client.login(username=user.username, password=PASSWORD)
        html = self.client.get(reverse("index")).content.decode()
        self.assertIn('id="installAppBtn"', html)
        self.assertIn("install-app.js", html)
        self.assertIn(reverse("service-worker"), html)
